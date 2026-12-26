"""Publish one immutable branch per source PR. Never update or delete a ref.

Use a dedicated repository-scoped GitHub write credential in this process
only. A request in the UI cannot choose a host, supply a credential or trigger
a write by itself. Pass the write token on standard input from a secret store.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from app.agents.fixer.pipeline import draft_pr_payload
from app.core.config import settings
from app.core.http_client import create_integration_http_client
from app.db.postgres import get_session_factory
from app.services import (
    change_hosts,
    github_webhook_auth,
    pytest_delivery_approval as delivery,
)
from app.services.change_source import DELIVERY_PREFIX, github_repository
from app.services.url_safety import IntegrationScope, egress_block_reason

Check = Callable[[], Awaitable[delivery.Bundle]]


class Unavailable(Exception):
    """Only fixed messages. Never include host text or credentials."""


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise Unavailable
    return value


def _branch(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,199}", value)
        or ".." in value
        or value.startswith(DELIVERY_PREFIX)
        or any(
            not part or part.startswith(".") or part.endswith((".", ".lock"))
            for part in value.split("/")
        )
    ):
        raise Unavailable
    return value


def _check_paths(bundle: delivery.Bundle, tree: dict) -> None:
    # Never replace an existing file, traverse a link or rely on a truncated listing.
    if tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
        raise Unavailable
    paths = {
        item["path"].casefold(): (item["path"], item["type"]) for item in tree["tree"]
    }
    if len(paths) != len(tree["tree"]):
        raise Unavailable
    for file in bundle.files:
        file.patch()
        if file.path.casefold() in paths:
            raise Unavailable
        parts = file.path.split("/")
        for i in range(1, len(parts)):
            parent = "/".join(parts[:i])
            hit = paths.get(parent.casefold())
            if hit and hit != (parent, "tree"):
                raise Unavailable


def _body(bundle: delivery.Bundle, commit: str) -> str:
    lines = [
        f"<!-- testlookup-delivery:{bundle.request}:{bundle.head}:{commit} -->",
        f"Reviewed pytest files for #{bundle.number} at `{bundle.head}`.",
        "Each passed discovery, repeatability, fault detection and added coverage.",
        "",
    ]
    for item in bundle.files:
        lines.append(
            f"- `{item.path}` · case `{item.case}` · additional faults caught: {', '.join(item.additional)}"
        )
    return "\n".join(lines)


class GitHub:
    def __init__(
        self, client: httpx.AsyncClient, bundle: delivery.Bundle, check: Check
    ):
        self.client = client
        self.bundle = bundle
        self.check = check
        self.root = bundle.api_base + "/repos/" + bundle.repository
        self.branch = DELIVERY_PREFIX + bundle.request.hex

    async def _call(self, method: str, url: str, **kwargs: Any) -> Any:
        if settings.AI_OFFLINE_MODE:
            raise Unavailable
        async with self.client.stream(method, url, **kwargs) as response:
            if response.status_code not in (200, 201):
                raise Unavailable
            raw = bytearray()
            async for part in response.aiter_bytes(chunk_size=65536):
                if len(raw) + len(part) > 8 * 1024 * 1024:
                    raise Unavailable
                raw.extend(part)
            return json.loads(raw)

    async def _target(self) -> str:
        b = self.bundle
        pr = await self._call("GET", self.root + f"/pulls/{b.number}")
        head = pr["head"]
        if (
            pr["number"] != b.number
            or pr["state"] != "open"
            or pr["draft"] is not False
            or pr.get("merged") is not False
            or _sha(head["sha"]) != b.head
            or _sha(pr["base"]["sha"]) != b.base
            or head["repo"]["fork"] is not False
            or github_repository(head["repo"]["full_name"]) != b.repository
            or github_repository(pr["base"]["repo"]["full_name"]) != b.repository
        ):
            raise Unavailable
        branch = _branch(head["ref"])
        ref = await self._call(
            "GET", self.root + "/git/ref/heads/" + quote(branch, safe="/")
        )
        if (
            ref["ref"] != "refs/heads/" + branch
            or ref["object"]["type"] != "commit"
            or ref["object"]["sha"] != b.head
        ):
            raise Unavailable
        return branch

    async def write(
        self,
        branch: str,
        suffix: str,
        data: dict,
        *,
        existing: dict | None = None,
        expected_head: str | None = None,
    ) -> dict:
        if await self.check() != self.bundle or await self._target() != branch:
            raise Unavailable
        body_only = existing is not None
        if body_only and (
            not re.fullmatch(r"/pulls/[1-9][0-9]*", suffix) or set(data) != {"body"}
        ):
            raise Unavailable
        if not body_only and suffix not in {
            "/git/trees",
            "/git/commits",
            "/git/refs",
            "/pulls",
        }:
            raise Unavailable
        if existing is not None:
            current = await self._call("GET", self.root + suffix)
            for key in ("number", "body", "draft", "state", "user", "head", "base"):
                if current[key] != existing[key]:
                    raise Unavailable
        if expected_head:
            await self._check_ref(expected_head)
        response = await self._call(
            "PATCH" if body_only else "POST", self.root + suffix, json=data
        )
        if not isinstance(response, dict):
            raise Unavailable
        return response

    async def run(self) -> str:
        b = self.bundle
        target = await self._target()
        account = await self._call("GET", b.api_base + "/user")
        if type(account.get("id")) is not int or account["id"] <= 0:
            raise Unavailable
        name = b.repository.split("/")[0] + ":" + self.branch
        matches = await self._call(
            "GET", self.root + "/pulls", params={"state": "all", "head": name}
        )
        if not isinstance(matches, list) or len(matches) > 1:
            raise Unavailable
        if matches:
            return await self._existing(target, matches[0], account["id"])
        refs = await self._call(
            "GET", self.root + "/git/matching-refs/heads/" + self.branch
        )
        if refs != []:
            raise Unavailable
        tree = await self._call(
            "GET", self.root + f"/git/trees/{b.head}", params={"recursive": "1"}
        )
        _check_paths(b, tree)
        payload = [
            {
                "path": item.path,
                "mode": "100644",
                "type": "blob",
                "content": item.content,
            }
            for item in b.files
        ]
        created = await self.write(
            target, "/git/trees", {"base_tree": _sha(tree["sha"]), "tree": payload}
        )
        commit = await self.write(
            target,
            "/git/commits",
            {
                "message": f"Add reviewed pytest coverage for #{b.number}",
                "tree": _sha(created["sha"]),
                "parents": [b.head],
            },
        )
        sha = _sha(commit["sha"])
        ref = await self.write(
            target, "/git/refs", {"ref": "refs/heads/" + self.branch, "sha": sha}
        )
        if ref.get("ref") != "refs/heads/" + self.branch or ref["object"]["sha"] != sha:
            raise Unavailable
        pr = await self.write(
            target,
            "/pulls",
            draft_pr_payload(
                title=f"Reviewed pytest coverage for #{b.number}",
                branch=self.branch,
                base=target,
                body=_body(b, sha),
            ),
            expected_head=sha,
        )
        return self._verify(pr, target, sha, account["id"])

    async def _check_ref(self, sha: str) -> None:
        ref = await self._call("GET", self.root + "/git/ref/heads/" + self.branch)
        if ref["ref"] != "refs/heads/" + self.branch or ref["object"]["sha"] != sha:
            raise Unavailable

    def _verify(self, pr: dict, target: str, sha: str, owner: int) -> str:
        b = self.bundle
        if (
            type(pr["number"]) is not int
            or pr["number"] <= 0
            or pr["state"] != "open"
            or pr["draft"] is not True
            or pr["user"]["id"] != owner
            or pr["head"]["ref"] != self.branch
            or pr["head"]["sha"] != sha
            or pr["base"]["ref"] != target
            or pr["base"]["sha"] != b.head
            or any(
                github_repository(pr[side]["repo"]["full_name"]) != b.repository
                for side in ("head", "base")
            )
        ):
            raise Unavailable
        return f"{github_webhook_auth.web_origin(b.api_base)}/{b.repository}/pull/{pr['number']}"

    async def _existing(self, target: str, pr: dict, owner: int) -> str:
        sha = _sha(pr["head"]["sha"])
        url = self._verify(pr, target, sha, owner)
        await self._check_ref(sha)
        body = _body(self.bundle, sha)
        old = pr["body"]
        if old == body:
            return url
        # Additional acceptances cannot be pushed to a branch that now exists.
        # Preserve the existing review and any human edits. Add a single notice.
        if not old.startswith(body.splitlines()[0] + "\n"):
            raise Unavailable
        notice = "Additional revisions may be available as patches in TestLookup. This branch has not been changed."
        if notice not in old:
            await self.write(
                target,
                f"/pulls/{pr['number']}",
                {"body": old + "\n\n" + notice},
                existing=pr,
                expected_head=sha,
            )
        return url + " — download additional patches in TestLookup."


async def publish(
    project: UUID, approval: UUID, api_base: str, repository: str, token: str
) -> str:
    sessions = get_session_factory()

    async def check() -> delivery.Bundle:
        async with sessions.begin() as db:
            return await delivery.approved(db, project, approval)

    bundle = await check()
    if (
        settings.AI_OFFLINE_MODE
        or bundle.api_base != change_hosts.https_base(api_base)
        or bundle.repository != github_repository(repository)
        or not re.fullmatch(r"[!-~]{8,1024}", token)
        or await egress_block_reason(bundle.api_base, scope=IntegrationScope.GITHUB)
    ):
        raise Unavailable
    async with create_integration_http_client(
        scope=IntegrationScope.GITHUB, timeout=15
    ) as client:
        client.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            }
        )
        return await GitHub(client, bundle, check).run()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=UUID, required=True)
    parser.add_argument("--approval", type=UUID, required=True)
    parser.add_argument("--api-base", required=True)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    if sys.stdin.isatty():
        raise SystemExit("Supply the dedicated repository token through a secret pipe.")
    try:
        async with asyncio.timeout(120):
            url = await publish(
                args.project,
                args.approval,
                args.api_base,
                args.repository,
                sys.stdin.readline(1026).strip(),
            )
    except Exception:
        raise SystemExit(
            "Delivery could not be verified. Check for a draft or an existing branch before retrying. Download the accepted patch in TestLookup."
        ) from None
    sys.stdout.write(url + "\n")


if __name__ == "__main__":
    from app.worker.loop_runner import run_async

    run_async(main(), close_on_exit=True)
