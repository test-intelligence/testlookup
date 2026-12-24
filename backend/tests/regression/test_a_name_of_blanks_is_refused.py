"""A name that is stored without the blanks around it may not be all blanks.

The blanks were counted first and cut off afterwards: three spaces passed as three characters, and the suite, the release
or the agent was stored with an empty name. A rule with such a target release never matched one.
"""
from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.models import schemas
from app.routers import release_attribution_rules, releases

ID = str(uuid.UUID(int=1))
AGENT = {"name": "Bot", "purpose": "Triage", "sponsor_user_id": ID, "project_ids": [ID]}
RULE = {"name": "Main", "match_field": "branch", "match_pattern": "main"}

FIELDS = [
    (schemas.TestSuiteCreate, "name", {"project_id": ID}, 500), (schemas.TestSuiteUpdate, "name", {}, 500),
    (releases.ReleaseIn, "name", {"project_id": ID}, 255), (releases.ReleaseUpdate, "name", {}, 255),
    (releases.PhaseIn, "name", {}, 255), (releases.PhaseUpdate, "name", {}, 255),
    (release_attribution_rules.AttributionRuleIn, "target_release_name", RULE, 255),
    (release_attribution_rules.AttributionRuleUpdate, "target_release_name", {}, 255),
    (schemas.AgentPrincipalCreate, "name", AGENT, 100), (schemas.AgentPrincipalCreate, "purpose", AGENT, 2000),
    (schemas.AgentPrincipalUpdate, "purpose", {}, 2000), (schemas.AgentPrincipalRevoke, "reason", {}, 500),
    (schemas.AgentKeyCreate, "name", {"project_id": ID, "scopes": ["project:read"]}, 100),
]


@pytest.mark.parametrize(("model", "field", "others", "longest"), FIELDS,
                         ids=[f"{model.__name__}.{field}" for model, field, _others, _longest in FIELDS])
def test_the_blanks_are_cut_off_before_the_length_is_checked(model, field, others, longest):
    for refused in ("", "   ", "\t\n", "x" * (longest + 1)):
        with pytest.raises(ValidationError) as caught:
            model(**{**others, field: refused})
        assert [error["loc"] for error in caught.value.errors()] == [(field,)]
    assert getattr(model(**{**others, field: f"  {'x' * longest} \n"}), field) == "x" * longest
