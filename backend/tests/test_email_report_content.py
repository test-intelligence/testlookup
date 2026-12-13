"""Section eligibility must be valid for both role scopes at the moment of delivery."""
import pytest
from pydantic import ValidationError

from app.models.email_report_content import SECTIONS, EmailReportContentUpdate
from app.models.postgres import UserRole as Role
from app.services.notification.report_content import CEILINGS, effective_settings


@pytest.mark.parametrize("role,extra", [
    (Role.VIEWER, set()),
    (Role.TESTER, {"run", "suites", "failures"}),
    (Role.DEVELOPER, {"run", "suites", "failures", "ai"}),
    (Role.RELEASE_MANAGER, {"release"}),
    (Role.PROJECT_MANAGER, {"release"}),
    (Role.PRODUCT_MANAGER, {"release"}),
    *((role, {"run", "suites", "failures", "ai", "release"}) for role in (Role.QA_ENGINEER, Role.QA_LEAD, Role.ADMIN)),
])
def test_each_human_role_has_an_explicit_ceiling(role, extra):
    expected = {"project", "results", "trends"} | extra
    result = effective_settings((role,), (role,), {}, None)
    assert result.available == result.selected == expected
    assert result.using_defaults


def test_additional_roles_combine_and_both_scopes_constrain_email():
    broad = (Role.QA_ENGINEER,)
    narrow = (Role.VIEWER, Role.DEVELOPER)
    restricted = {Role.DEVELOPER.value: frozenset({"run", "failures", "release"})}
    settings = effective_settings(broad, narrow, restricted, ["run", "release", "stale", "ai"])
    assert settings.available == {"project", "results", "trends", "run", "failures"}
    assert settings.selected == {"run"}
    assert not settings.using_defaults
    assert "release" not in effective_settings(narrow, broad, {}, list(SECTIONS)).selected


def test_no_unrecognized_machine_role_and_no_default_on_explicit_empty():
    assert set(CEILINGS) == set(Role) - {Role.AGENT}
    roles = (Role.QA_ENGINEER,)
    assert effective_settings(roles, roles, {}, []).selected == set()
    assert effective_settings(roles, roles, {Role.QA_ENGINEER.value: frozenset()}, None).selected == set()


@pytest.mark.parametrize("payload", [
    {"sections": ["invented"]}, {"sections": "results"}, {}, {"sections": [], "user_id": "other"},
    {"sections": ["results"] * 9},
])
def test_selection_is_typed_bounded_and_personal(payload):
    with pytest.raises(ValidationError):
        EmailReportContentUpdate.model_validate(payload)
