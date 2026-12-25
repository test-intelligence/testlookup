"""Resolve an agent's effective configuration (architecture E4.2, sections 4.1 and 4.3).

Four layers, each allowed only to tighten the one above it::

    env ceiling        AI_OFFLINE_MODE, AI_LLM_PROVIDER_ALLOWLIST, the attempt and
                       timeout ceilings, AI_PIPELINE_DEADLINE_SECONDS
    global ai_config   provider, model, temperature, max_tokens, base_url, and an
                       offline override that can only turn egress off
    project AgentConfig  the stored ``agent_configs`` row, or the defaults
    request patch      ``AgentConfigPatch``, applied by ``apply_patch``

The offline clamp runs HERE, at resolve time, and not only when a config is
written: a project that stored a cloud provider before the environment flipped
to offline must not get that provider back. A tier whose provider the current
policy refuses falls back to the global ``ai_config`` model when that one is
permitted, and otherwise has no endpoint at all. Every change the resolver makes
is recorded in ``clamps`` with the layer that forced it.

A stored row is also clamped to ceilings lowered after it was written. A row
that no longer validates for any other reason (a tool that was removed, say) is
not guessed at: ``AgentConfigInvalid`` is raised and the caller refuses to run.

The resolved object never carries API keys; they stay in ``ai_config``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import uuid
from typing import Any, Literal, Mapping, Optional, TypeGuard

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import AgentConfig
from app.services import agent_config_service as configs
from app.services.agent_config_service import AgentConfigPatch, AgentConfigV1, apply_patch, default_config
from app.services.ai_config_resolver import apply_offline_ceiling, get_effective_ai_config
from app.services.llm_policy_service import (
    LLMPolicyViolation,
    REMOTE_PROVIDERS,
    configured_provider_allowlist,
    enforce_provider_policy,
    enforce_provider_policy_async,
)
from app.services.online_drift_service import has_active_drift_pin

LAYER_ENV = "env"
LAYER_AI_CONFIG = "ai_config"
LAYER_PROJECT = "project"
LAYER_REQUEST = "request"

TIERS: tuple[Literal["slm", "llm"], ...] = ("slm", "llm")


class AgentConfigInvalid(ValueError):
    """The stored configuration no longer validates, for a reason a clamp cannot fix."""

    def __init__(self, agent_id: str, errors: list[str]):
        self.agent_id = agent_id
        self.errors = errors
        super().__init__(f"{agent_id}: " + "; ".join(errors))


class Clamp(BaseModel):
    """One value the resolver changed, and which layer forced the change."""

    field: str
    layer: str
    requested: Any = None
    effective: Any = None
    reason: str


class ResolvedEndpoint(BaseModel):
    provider: str
    model: str
    temperature: float
    max_tokens: int
    base_url: Optional[str] = None
    source: str = Field(description="project: the agent config's own block; ai_config: inherited from the global config")


class ResolvedAgentConfig(BaseModel):
    agent_id: str
    source: str = Field(description="default when the project has no row")
    config_version: int
    patched: bool = False
    config: AgentConfigV1
    endpoints: dict[str, Optional[ResolvedEndpoint]]
    offline_mode: bool
    offline_mode_source: str
    offline_mode_env_pinned: bool
    clamps: list[Clamp] = Field(default_factory=list)


class FrozenAgentConfig(BaseModel):
    """Durable, credential-free project/request configuration for an invocation."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    agent_id: str
    source: str
    config_version: int
    patched: bool
    config: dict[str, Any]
    unavailable_tiers: list[Literal["slm", "llm"]] = Field(default_factory=list)
    clamps: list[Clamp] = Field(default_factory=list)


# -- env ceilings on a stored document ---------------------------------------------------


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _clamp_to_ceilings(doc: dict[str, Any], clamps: list[Clamp]) -> None:
    """Lower a stored document's attempts and timeout to today's environment."""
    deadline = int(settings.AI_PIPELINE_DEADLINE_SECONDS)
    timeout_limit = min(int(settings.AGENT_MAX_TIMEOUT_CEILING), deadline)
    timeout = doc.get("timeout_seconds")
    if _is_int(timeout) and timeout > timeout_limit:
        clamps.append(Clamp(
            field="timeout_seconds", layer=LAYER_ENV, requested=timeout, effective=timeout_limit,
            reason=f"AGENT_MAX_TIMEOUT_CEILING={settings.AGENT_MAX_TIMEOUT_CEILING}, "
                   f"AI_PIPELINE_DEADLINE_SECONDS={deadline}",
        ))
        doc["timeout_seconds"] = timeout = timeout_limit
    retry = doc.get("retry")
    if not isinstance(retry, dict) or not _is_int(retry.get("max_attempts")):
        return
    attempts = retry["max_attempts"]
    limit = int(settings.AGENT_MAX_ATTEMPTS_CEILING)
    reason = f"AGENT_MAX_ATTEMPTS_CEILING={limit}"
    if _is_int(timeout) and timeout > 0 and deadline // timeout < limit:
        limit = max(1, deadline // timeout)
        reason = f"attempts x timeout_seconds must fit AI_PIPELINE_DEADLINE_SECONDS={deadline}"
    if attempts > limit:
        clamps.append(Clamp(field="retry.max_attempts", layer=LAYER_ENV, requested=attempts, effective=limit, reason=reason))
        retry["max_attempts"] = limit


def config_in_force(agent_id: str, row: Optional[AgentConfig]) -> AgentConfigV1:
    """The policy a run uses: the stored one lowered to today's ceilings, or the defaults.

    ``agent_config_service.serialize`` shows a row as it was stored, also when a
    ceiling lowered since makes it invalid. Whoever works with the policy reads
    it here instead of failing on that.
    """
    doc = copy.deepcopy(configs.serialize(agent_id, row)["config"])
    _clamp_to_ceilings(doc, [])
    return AgentConfigV1.model_validate(doc)


# -- provider policy per tier ----------------------------------------------------------------


def _policy_refusal(provider: str, ai: Mapping[str, Any]) -> Optional[tuple[str, str]]:
    """``(layer, reason)`` when current policy refuses ``provider``, else ``None``.

    ``base_url`` is not passed here, so this makes no DNS lookup; the async
    resolver checks endpoint residency separately.
    """
    offline = bool(ai.get("offline_mode"))
    try:
        enforce_provider_policy(provider, offline=offline, base_url=None)
    except LLMPolicyViolation as exc:
        allowlist = configured_provider_allowlist()
        if allowlist and provider not in allowlist:
            return LAYER_ENV, str(exc)
        if offline and provider in REMOTE_PROVIDERS and not ai.get("offline_mode_env_pinned"):
            return LAYER_AI_CONFIG, str(exc)
        return LAYER_ENV, str(exc)
    return None


def _global_endpoint(ai: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    provider = str(ai.get("provider") or "").strip().lower()
    model = str(ai.get("model") or "").strip()
    if not provider or not model:
        return None
    return {
        "provider": provider,
        "model": model,
        "temperature": float(ai.get("temperature") or 0.0),
        "max_tokens": int(ai.get("max_tokens") or 1024),
        "base_url": ai.get("base_url") or None,
        "source": LAYER_AI_CONFIG,
    }


def _endpoint(tier: str, config: AgentConfigV1, ai: Mapping[str, Any], clamps: list[Clamp]) -> Optional[ResolvedEndpoint]:
    fallback = _global_endpoint(ai)
    block = getattr(config.model, tier)
    if block is None:
        candidate = fallback
    else:
        candidate = {
            "provider": block.provider,
            "model": block.model,
            "temperature": block.temperature,
            "max_tokens": block.max_tokens,
            # Endpoints come only from the environment and the global config, and
            # only for the provider they were configured for.
            "base_url": fallback["base_url"] if fallback and fallback["provider"] == block.provider else None,
            "source": LAYER_PROJECT,
        }
    if candidate is None:
        return None
    refusal = _policy_refusal(candidate["provider"], ai)
    if refusal is None:
        return ResolvedEndpoint(**candidate)
    layer, reason = refusal
    replacement = None
    if candidate["source"] == LAYER_PROJECT and fallback is not None and _policy_refusal(fallback["provider"], ai) is None:
        replacement = fallback
    clamps.append(Clamp(
        field=f"model.{tier}.provider", layer=layer, requested=candidate["provider"],
        effective=replacement["provider"] if replacement else None, reason=reason,
    ))
    return ResolvedEndpoint(**replacement) if replacement else None


# -- resolution ------------------------------------------------------------------------------------


def resolve(
    agent_id: str,
    *,
    global_ai_config: Mapping[str, Any],
    stored: Optional[Mapping[str, Any]] = None,
    config_version: int = 0,
    patch: Optional[AgentConfigPatch] = None,
    drift_pin_active: bool = False,
) -> ResolvedAgentConfig:
    """The effective configuration of one agent. Pure: no I/O and no DNS.

    ``stored`` is the project's document with ``enabled`` and ``mode`` merged in,
    or ``None`` for the defaults. Raises ``AgentConfigInvalid`` for a stored row
    no clamp can repair, and ``OverrideRejected`` for a patch that loosens.
    """
    clamps: list[Clamp] = []
    # env > global: re-clamp even a dict that was clamped when it was cached.
    ai = apply_offline_ceiling(dict(global_ai_config or {}))

    if stored is None:
        source = "default"
        config = default_config(agent_id)
    else:
        source = LAYER_PROJECT
        doc = copy.deepcopy(dict(stored))
        doc["agent_id"] = agent_id
        _clamp_to_ceilings(doc, clamps)
        try:
            config = AgentConfigV1.model_validate(doc)
        except ValidationError as exc:
            raise AgentConfigInvalid(agent_id, [str(err.get("msg", "")) for err in exc.errors()]) from exc

    if patch is not None:
        patched = apply_patch(config, patch)
        if drift_pin_active:
            from app.services.tier_comparison_service import is_quality_downgrade  # noqa: PLC0415

            if is_quality_downgrade(config, patched):
                raise configs.OverrideRejected([
                    "tier downgrade is pinned until the eval-drift review is closed"
                ])
        config = patched

    if drift_pin_active:
        requested_policy = config.review.policy
        requested_auto = config.review.auto_reviewer
        requested_second_model = config.review.second_model_check
        requested_tier_downgrade = config.override_policy.allow_tier_downgrade
        config.review.policy = "human_required"
        config.review.auto_reviewer = False
        config.review.second_model_check = False
        config.override_policy.allow_tier_downgrade = False
        changes = (
            ("review.policy", requested_policy, "human_required"),
            ("review.auto_reviewer", requested_auto, False),
            ("review.second_model_check", requested_second_model, False),
            (
                "override_policy.allow_tier_downgrade",
                requested_tier_downgrade,
                False,
            ),
        )
        for field, requested, effective in changes:
            if requested != effective:
                clamps.append(Clamp(
                    field=field,
                    layer="eval_drift",
                    requested=requested,
                    effective=effective,
                    reason="capability drift review is pending",
                ))

    endpoints: dict[str, Optional[ResolvedEndpoint]] = {
        tier: _endpoint(tier, config, ai, clamps) for tier in TIERS
    }
    return ResolvedAgentConfig(
        agent_id=agent_id,
        source=source,
        config_version=int(config_version),
        patched=patch is not None,
        config=config,
        endpoints=endpoints,
        offline_mode=bool(ai["offline_mode"]),
        offline_mode_source=str(ai["offline_mode_source"]),
        offline_mode_env_pinned=bool(ai["offline_mode_env_pinned"]),
        clamps=clamps,
    )


async def resolve_for_project(
    db: AsyncSession,
    project_id: uuid.UUID,
    agent_id: str,
    *,
    patch: Optional[AgentConfigPatch] = None,
    global_ai_config: Optional[Mapping[str, Any]] = None,
) -> ResolvedAgentConfig:
    """``resolve`` against the stored row and the live global config, plus endpoint residency."""
    row = await configs.get_config_row(db, project_id, agent_id)
    stored: Optional[dict[str, Any]] = None
    version = 0
    if row is not None:
        stored = {**dict(row.config or {}), "enabled": bool(row.enabled), "mode": row.mode}
        version = int(row.config_version)
    drift_pin_active = await has_active_drift_pin(db, project_id, agent_id)
    ai_config = (
        global_ai_config
        if global_ai_config is not None
        else await get_effective_ai_config()
    )
    resolved = resolve(
        agent_id,
        global_ai_config=ai_config,
        stored=stored,
        config_version=version,
        patch=patch,
        drift_pin_active=drift_pin_active,
    )
    await _apply_endpoint_residency(resolved)
    return resolved


async def _apply_endpoint_residency(resolved: ResolvedAgentConfig) -> None:
    """Recheck every custom endpoint against the live environment policy."""
    for tier, endpoint in list(resolved.endpoints.items()):
        if endpoint is None or not endpoint.base_url:
            continue
        try:
            await enforce_provider_policy_async(endpoint.provider, offline=resolved.offline_mode, base_url=endpoint.base_url)
        except LLMPolicyViolation:
            resolved.endpoints[tier] = None
            resolved.clamps.append(Clamp(
                field=f"model.{tier}.endpoint",
                layer=LAYER_ENV,
                requested=endpoint.provider,
                effective=None,
                reason="endpoint refused by live provider policy",
            ))


def freeze_for_invocation(resolved: ResolvedAgentConfig) -> dict[str, Any]:
    """Freeze effective values without persisting credentials or ``base_url``.

    Missing project endpoint blocks inherit the resolved global provider/model.
    Materialising those blocks here prevents later global model changes from
    changing an accepted invocation. The live environment and endpoint policy
    are still re-applied by :func:`resolve_frozen_for_project` at execution.
    """
    config = resolved.config.model_dump(mode="json")
    unavailable_tiers: list[Literal["slm", "llm"]] = []
    for tier in TIERS:
        endpoint = resolved.endpoints[tier]
        if endpoint is None:
            config["model"][tier] = None
            unavailable_tiers.append(tier)
            continue
        config["model"][tier] = {
            "provider": endpoint.provider,
            "model": endpoint.model,
            "temperature": endpoint.temperature,
            "max_tokens": endpoint.max_tokens,
        }
    return FrozenAgentConfig(
        agent_id=resolved.agent_id,
        source=resolved.source,
        config_version=resolved.config_version,
        patched=resolved.patched,
        config=config,
        unavailable_tiers=unavailable_tiers,
        clamps=resolved.clamps,
    ).model_dump(mode="json")


def endpoint_authority_fingerprint(resolved: ResolvedAgentConfig) -> str:
    """Hash credential-free endpoint identity without persisting its URL."""
    authority: dict[str, Any] = {}
    for tier in TIERS:
        endpoint = resolved.endpoints[tier]
        authority[tier] = None if endpoint is None else {
            "provider": endpoint.provider,
            "model": endpoint.model,
            "temperature": endpoint.temperature,
            "max_tokens": endpoint.max_tokens,
            "source": endpoint.source,
            "base_url_sha256": (
                hashlib.sha256(endpoint.base_url.encode("utf-8")).hexdigest()
                if endpoint.base_url
                else None
            ),
        }
    canonical = json.dumps(authority, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def resolve_frozen_for_project(
    snapshot: Mapping[str, Any],
    *,
    expected_agent_id: str,
    db: AsyncSession,
    project_id: uuid.UUID,
    global_ai_config: Optional[Mapping[str, Any]] = None,
) -> ResolvedAgentConfig:
    """Restore an invocation snapshot under today's one-way safety ceilings."""
    try:
        frozen = FrozenAgentConfig.model_validate(snapshot)
    except ValidationError as exc:
        raise AgentConfigInvalid(expected_agent_id, [str(err.get("msg", "")) for err in exc.errors()]) from exc
    if frozen.agent_id != expected_agent_id:
        raise AgentConfigInvalid(
            expected_agent_id,
            [f"frozen agent_id {frozen.agent_id!r} does not match {expected_agent_id!r}"],
        )
    drift_pin_active = await has_active_drift_pin(db, project_id, expected_agent_id)
    ai_config = (
        global_ai_config
        if global_ai_config is not None
        else await get_effective_ai_config()
    )
    resolved = resolve(
        expected_agent_id,
        global_ai_config=ai_config,
        stored=frozen.config,
        config_version=frozen.config_version,
        drift_pin_active=drift_pin_active,
    )
    resolved.source = frozen.source
    resolved.patched = frozen.patched
    for tier in frozen.unavailable_tiers:
        resolved.endpoints[tier] = None
    resolved.clamps = [*frozen.clamps, *resolved.clamps]
    await _apply_endpoint_residency(resolved)
    return resolved


async def resolve_for_pipeline(
    db: AsyncSession,
    pipeline: Any,
    project_id: uuid.UUID,
    agent_id: str,
) -> ResolvedAgentConfig:
    """Use an invocation's frozen config, falling back to the live project row."""
    metadata = (
        dict(pipeline.execution_metadata)
        if pipeline is not None and isinstance(pipeline.execution_metadata, dict)
        else {}
    )
    snapshots = metadata.get("resolved_agent_configs")
    snapshot = snapshots.get(agent_id) if isinstance(snapshots, dict) else None
    if isinstance(snapshot, dict):
        return await resolve_frozen_for_project(
            snapshot,
            expected_agent_id=agent_id,
            db=db,
            project_id=project_id,
        )
    # Older runs froze only the validated project document. Use it rather than
    # silently re-reading a newer project row; current one-way environment
    # ceilings and provider policy are still applied by ``resolve``.
    workflow_configs = metadata.get("workflow_agent_configs")
    frozen_config = (
        workflow_configs.get(agent_id)
        if isinstance(workflow_configs, dict)
        else None
    )
    if isinstance(frozen_config, dict):
        versions = metadata.get("agent_config_versions")
        version = (
            int(versions.get(agent_id, 0))
            if isinstance(versions, dict)
            else 0
        )
        resolved = resolve(
            agent_id,
            global_ai_config=await get_effective_ai_config(),
            stored=frozen_config,
            config_version=version,
        )
        await _apply_endpoint_residency(resolved)
        return resolved
    return await resolve_for_project(db, project_id, agent_id)


def invocation_refusal(resolved: ResolvedAgentConfig, *, project_id: uuid.UUID) -> Optional[str]:
    """Why this project may not invoke the agent, or ``None``.

    ``AgentConfigV1`` already refuses an enabled agent whose mode cannot run its
    capability, so a resolved config only needs its ``enabled`` flag checked.
    """
    if resolved.config.enabled:
        return None
    return (
        f"{resolved.agent_id} is disabled for this project. Enable it with "
        f"PUT /api/v1/projects/{project_id}/agent-configs/{resolved.agent_id}"
    )


__all__ = [
    "AgentConfigInvalid",
    "Clamp",
    "FrozenAgentConfig",
    "LAYER_AI_CONFIG",
    "LAYER_ENV",
    "LAYER_PROJECT",
    "LAYER_REQUEST",
    "ResolvedAgentConfig",
    "ResolvedEndpoint",
    "invocation_refusal",
    "endpoint_authority_fingerprint",
    "freeze_for_invocation",
    "resolve",
    "resolve_for_pipeline",
    "resolve_for_project",
    "resolve_frozen_for_project",
]
