"""Prepare the PR benchmark offline or run one explicitly named project model."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from app.services import pr_draft_generation as generation
from app.services import pr_draft_model as provider
from app.services.prompt_registry import get_prompt
from tests.pr_draft_benchmark import ROOT
from tests.pr_draft_replay import REPOSITORY, contexts

VERSION = 1


def private_file(path: Path):
    """Exclusive creation makes a repeated command fail before the first model call."""
    if path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Choose an output outside the repository.")
    return open(path, "x", encoding="utf-8", newline="", opener=_private_open)


def _private_open(name, flags):
    return os.open(name, flags, 0o600)


def prepare(byte_budget: int) -> dict:
    """Check every historical input. Emit counts and digests, never model results."""
    if not 128 <= byte_budget <= 32768:
        raise ValueError("Select an input budget from 128 through 32768 bytes.")
    return {
        "fixture_version": VERSION,
        "mode": "preparation",
        "prompt_version": get_prompt(generation.PROMPT).version_tag,
        "budget_bytes": byte_budget,
        "samples": [
            {
                "pr": number,
                "digest": ctx.digest,
                "bytes": len(ctx.payload.encode()),
                "items": len(ctx.items),
                "omissions": len(ctx.omitted),
                "changes": sum(
                    p.kind in ("added", "removed") for p in ctx.items.values()
                ),
            }
            for number, ctx in contexts(byte_budget)
        ],
    }


async def project_policy(project_id: UUID) -> tuple[tuple[str, ...], int, UUID, str]:
    """Evaluate only with an active sponsor and this repository's project budget."""
    from app.db.postgres import get_session_factory
    from app.models.postgres import ChangeRequestSettings, GitHubIntegration
    from app.services import pr_draft_author
    from app.services.github_checks_service import get_integration
    from app.services.github_webhook_auth import web_origin

    sessions = get_session_factory()
    async with sessions() as db:
        sponsor, _ = await pr_draft_author.check_authority(db, project_id)
        integration: GitHubIntegration | None = await get_integration(db, project_id)
        rules = await db.get(ChangeRequestSettings, project_id)
        if (
            not integration
            or not rules
            or not rules.enabled
            or not rules.target_hash
            or web_origin(integration.api_base_url) != "https://github.com"
            or f"{integration.repo_owner}/{integration.repo_name}".lower() != REPOSITORY
        ):
            raise ValueError("The selected project is not bound to this benchmark.")
        return tuple(rules.excluded_paths), rules.max_cases, sponsor.id, rules.target_hash


async def run(
    path: Path, project: UUID, expected_provider: str, expected_model: str
) -> int:
    """Write private, versioned JSONL. Stop on any provider or admission failure."""
    with private_file(path) as output:
        policy = await project_policy(project)
        client = await provider.DraftModel.for_project(project)
        endpoint = client.endpoint
        if (endpoint.provider, endpoint.model) != (expected_provider, expected_model):
            raise ValueError("The selected model changed.")
        run_id = str(uuid4())
        paths, case_limit, _, _ = policy
        budget = client.context_budget()

        async def get_limit() -> int:
            if (
                await provider.configured_endpoint() != endpoint
                or await project_policy(project) != policy
            ):
                raise ValueError("The project policy or endpoint changed.")
            return case_limit

        # Fail before any billable request if the checkout is shallow.
        prepared = list(contexts(budget, paths))
        if not prepared or any(not ctx.items for _, ctx in prepared):
            raise ValueError("A historical input is empty.")
        for number, ctx in prepared:
            record = {
                "fixture_version": VERSION,
                "run_id": run_id,
                "pr": number,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "prompt_version": get_prompt(generation.PROMPT).version_tag,
                "provider": endpoint.provider,
                "model": endpoint.model,
                "max_tokens": endpoint.max_tokens,
                "temperature": endpoint.temperature,
                "case_limit": case_limit,
                "context_bytes": budget,
                "digest": ctx.digest,
                "evidence": {k: asdict(v) for k, v in ctx.items.items()},
                "omitted": [asdict(o) for o in ctx.omitted],
            }
            start_calls, start_tokens, start_cost = (
                client.calls,
                client.tokens,
                client.cost_usd,
            )
            client.estimated = False
            try:
                answer = await generation.generate(ctx, get_limit, client)
            except generation.InvalidDraftOutput:
                record.update(outcome="invalid", answer=None)
            except Exception:
                record.update(outcome="failed", answer=None)
            else:
                record.update(
                    outcome="drafted" if answer.cases else "no_tests",
                    answer=answer.model_dump(),
                )
            record.update(
                replies=client.calls - start_calls,
                tokens=client.tokens - start_tokens,
                cost_usd=client.cost_usd - start_cost,
                estimated=client.estimated,
                usage_uncertain=client.uncertain_usage,
            )
            output.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
            if record["outcome"] == "failed":
                return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("prepare", help="Only check the historical inputs")
    plan.add_argument("--bytes", type=int, default=30_000)
    live = sub.add_parser(
        "run", help="May incur charges against the configured project budget"
    )
    live.add_argument("--project-id", type=UUID, required=True)
    live.add_argument("--provider", required=True)
    live.add_argument("--model", required=True)
    live.add_argument("--output", type=Path, required=True)
    live.add_argument("--send-historical-changes", action="store_true", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        print(json.dumps(prepare(args.bytes), indent=2))
        return 0
    try:
        return asyncio.run(run(args.output, args.project_id, args.provider, args.model))
    except Exception:
        parser.error(
            "Evaluation stopped. Check the project, model, pricing, history and new private output path."
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
