"""Every route that changes something: the lowest role that may, and a call that is well formed."""

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from api_routes import ROUTES
from roles_support import mark
from sweep_access_reading_support import (
    READS,
    REFUSED,
    WHEN,
    absent,
    in_two_goes,
    marks_in,
    name_of,
    query_for,
    sources_of,
)
from sweep_access_support import (
    AGENT,
    FINE,
    IN_QUERY,
    NOWHERE,
    many,
    names_in_query,
    path_for,
    schema_of,
    sent,
    value_of,
)

#: ROLE METHOD path body @path_parameter=object ?query
#: The role is the lowest one that may. OWN: only the person whose thing it is. SELF: the caller's own
#: account, nobody else's can be named. OPEN: no signed-in role, a secret or nothing at all lets the caller in.
#: READ: changes nothing, any member may. LEFT: not called, see LEFT_OUT. In a body "~" is a text that names the route and the caller, "@name" an object of the project.
TABLE = r"""
OPEN POST auth/invitations/preview
OPEN POST auth/invitations/accept
OPEN POST auth/password/forgot
OPEN POST auth/password/reset
OPEN POST auth/register
OPEN POST auth/login
OPEN POST auth/dev-login
OPEN POST auth/demo-login
OPEN POST auth/refresh
OPEN POST auth/mfa/verify
OPEN POST auth/mfa/enroll/start
OPEN POST auth/mfa/enroll/confirm
OPEN POST feedback/jira-webhook
OPEN POST /webhooks/minio
OPEN POST /ws/events/{run_id}
OPEN POST sso/slo
OPEN POST sso/acs
OPEN POST sso/exchange
OPEN POST observability/frontend
LEFT POST auth/first-time-reset
SELF PATCH auth/me {"full_name":"~"}
SELF POST auth/me/dismissals {"dismissal_key":"sweep"}
LEFT POST auth/logout
LEFT POST auth/change-password
LEFT POST auth/mfa/disable
LEFT POST auth/mfa/recovery-codes
OWN DELETE auth/sessions/{sign_in_id}
QA_ENGINEER POST stream/sessions {"client_name":"~"}
QA_ENGINEER DELETE stream/sessions/{session_id}
OPEN POST stream/events/batch
QA_ENGINEER POST stream/ingest {"run_id":"@live_run","events":[{"event_type":"test_result","test_name":"~","status":"PASSED"}]}
QA_ENGINEER POST stream/http-exchanges {"session_id":"@live_session","run_id":"@live_run","test_name":"@live_test","exchanges":[{"method":"GET","url":"https://api.example.com/x","status_code":500,"response_body":"~"}]}
ADMIN POST sso/configs {"display_name":"~","provider_type":"OIDC","oidc_issuer":"https://192.88.99.1/i","oidc_client_id":"x"}
ADMIN PATCH sso/configs/{config_id}
ADMIN DELETE sso/configs/{config_id}
ADMIN POST sso/configs/{config_id}/preview-role
ADMIN POST sso/configs/{config_id}/test
OPEN POST scim/v2/Users
OPEN PUT scim/v2/Users/{user_id}
OPEN PATCH scim/v2/Users/{user_id}
OPEN DELETE scim/v2/Users/{user_id}
OPEN POST scim/v2/Groups
OPEN PUT scim/v2/Groups/{group_id}
OPEN PATCH scim/v2/Groups/{group_id}
OPEN DELETE scim/v2/Groups/{group_id}
ADMIN POST admin/dlq/{entry_id}/replay
ADMIN POST admin/maintenance/backfill-placeholder-test-cases
ADMIN POST admin/maintenance/backfill-unassigned-failures
ADMIN POST admin/maintenance/drain-active-live-sessions
ADMIN POST admin/maintenance/outbox/requeue {"operation":"agent_pipeline","last_error":"~","dry_run":true}
ADMIN POST admin/maintenance/suite-membership-parity
LEFT POST admin/maintenance/suite-membership-cutover
QA_LEAD POST projects/{project_id}/export
ADMIN POST projects/import
ADMIN POST project-imports/uploads {"client_token":"@uuid","name":"~","bytes":10,"parts":1,"sha256":"@sha"}
ADMIN PUT project-imports/uploads/{data_job_id}/parts/{part_number}
ADMIN POST project-imports/uploads/{data_job_id}/complete
QA_LEAD POST project-data-jobs/{data_job_id}/download-ticket
QA_LEAD POST projects {"name":"~","slug":"@slug"}
QA_LEAD PUT projects/{project_id} {"description":"~"}
QA_LEAD DELETE projects/{project_id}
ADMIN POST projects/{project_id}/restore
ADMIN POST projects/{project_id}/reset {"mode":"runs","confirmation_name":"@project_name"}
ADMIN POST projects/{project_id}/default-qa-lead/reset-password
QA_ENGINEER POST runs/compare/report
ADMIN DELETE runs/{run_id} {"confirm":true,"reason":"~"}
QA_LEAD POST runs/{run_id}/release {"release_name":"~"}
QA_ENGINEER POST runs/{run_id}/recover-live @run_id=live_done_run
QA_ENGINEER POST search/reindex
SELF DELETE search/recent
QA_ENGINEER POST analyze {"test_case_id":"@test","service_name":"~"}
QA_ENGINEER POST analytics/defects {"title":"~","severity":"P2"}
QA_ENGINEER POST analytics/notify-owner {"test_name":"@test_name"}
QA_ENGINEER POST analytics/classify-uncategorized {"category":"INFRASTRUCTURE"}
QA_ENGINEER POST integrations/jira {"project_key":"QA","test_case_id":"@test","test_name":"~","run_id":"@run1","ai_summary":"~","recommended_action":"~"}
SELF POST notifications/preferences {"channel":"slack","events":["run_failed"]}
OWN PUT notifications/preferences/{pref_id} {"channel":"email","events":["run_failed"],"email_override":"@mail"}
OWN DELETE notifications/preferences/{pref_id}
OWN POST notifications/history/{log_id}/read
SELF POST notifications/history/read-all
VIEWER PUT notifications/projects/{project_id}/email-report-content {"sections":["project"]}
QA_LEAD PUT notifications/projects/{project_id}/email-report-roles {"role":"TESTER","allowed_sections":["project"]}
QA_LEAD PUT notifications/projects/{project_id}/transition-policy {"consecutive_failure_threshold":8}
SELF POST notifications/test {"channel":"email"}
SELF POST mcp/write-approvals
OWN POST mcp/write-approvals/{approval_id}/decision
OWN POST mcp/write-approvals/{approval_id}/consume
OWN POST mcp/write-approvals/{approval_id}/execution
ADMIN PUT settings/smtp "smtp"
QA_LEAD POST settings/smtp/test
ADMIN PUT settings/ai {}
ADMIN POST settings/ai/embedding-index/rebuild
ADMIN PUT settings/integrations {}
ADMIN PUT settings/storage {}
ADMIN PUT settings/flags/{flag_key} {"enabled":false}
ADMIN DELETE settings/flags/{flag_key}
ADMIN PUT settings/mfa-policy {}
ADMIN PUT settings/retention-defaults {}
ADMIN POST settings/retention-defaults/enable {"confirmation":"no","preview_hash":"no"}
ADMIN PUT settings/review-gate {"enforced_from":null}
ADMIN PUT settings/scim-delete-action {"action":"deactivate"}
ADMIN POST settings/ai/ml/retrain
QA_ENGINEER POST agents/pipelines/trigger {"test_run_id":"@run0"}
QA_ENGINEER POST agents/pipelines/{pipeline_id}/retry
QA_ENGINEER POST agents/pipelines/{pipeline_id}/cancel
QA_ENGINEER POST agents/pipelines/bulk-trigger {"run_ids":["@run0"]}
QA_ENGINEER POST agents/pipelines/bulk-jobs/{bulk_job_id}/cancel
QA_ENGINEER POST agents/event-log/{event_id}/replay
QA_ENGINEER POST agents/defect-command
QA_ENGINEER POST agents/regression-watch
VIEWER POST agents/invocations/{invocation_id}/events/ticket
QA_ENGINEER POST agents/invocations/{invocation_id}/retry
QA_ENGINEER POST agents/invocations/{invocation_id}/cancel
QA_ENGINEER POST agents/{agent_id}/invoke {"input":{"agent_id":"agent.anomaly_detection.v1","payload":{"test_run_id":"@run1"}}}
QA_LEAD PUT projects/{project_id}/agent-configs/{agent_id} "agent_config"
QA_LEAD POST projects/{project_id}/workflows "new_workflow"
QA_LEAD PUT projects/{project_id}/workflows/defaults/{base} {"workflow_id":"@workflow"}
QA_LEAD DELETE projects/{project_id}/workflows/defaults/{base}
QA_LEAD PUT projects/{project_id}/workflows/{workflow_id} "workflow"
QA_LEAD DELETE projects/{project_id}/workflows/{workflow_id}
READ POST projects/{project_id}/workflows/{workflow_id}/validate
QA_LEAD POST projects/{project_id}/workflows/{workflow_id}/evaluate
QA_LEAD POST projects/{project_id}/workflows/{workflow_id}/publish {"version":1,"definition_sha256":"@sha"}
QA_LEAD POST projects/{project_id}/workflows/{workflow_id}/fork {"workflow_id":"@new_workflow","name":"~"}
VIEWER POST chat/sessions {"title":"~","active_test_run_id":"@run1","active_report_id":"@report","active_report_version":1}
OWN DELETE chat/sessions/{session_id}
OWN POST chat/sessions/{session_id}/messages {"message":"~"}
OWN POST chat/sessions/{session_id}/messages/stream {"message":"~"}
QA_ENGINEER POST feedback/{analysis_id} {"rating":"incorrect","corrected_category":"INFRASTRUCTURE","comment":"~"}
QA_ENGINEER PUT feedback/{analysis_id} {"rating":"incorrect","corrected_category":"TEST_DATA","comment":"~"}
QA_ENGINEER POST runs/{run_id}/decision-reports/{report_id}/feedback {"report_version":1,"feedback_kind":"claim_correction","claim_id":"~","correction_type":"category","corrected_value":"INFRASTRUCTURE","reason":"~","evidence_ids":["~"]}
ADMIN POST training/export
ADMIN POST training/finetune {"track":"classifier"}
ADMIN POST training/promote {"track":"classifier","model_name":"~"}
QA_ENGINEER POST projects/{project_id}/fix-outcomes {"fingerprint":"@fingerprint","outcome":"fixed","comment":"~"}
QA_ENGINEER POST deep-investigate/{run_id} {"mode":"offline"}
QA_ENGINEER POST deep-investigate/{run_id}/clusters/{cluster_id}/promote {"title":"~"}
QA_LEAD POST deep-investigate/defects/{defect_id}/review {"action":"reject","reason":"~"}
QA_LEAD POST release-readiness/{run_id}/override {"override_recommendation":"NO_GO","reason":"~"}
QA_LEAD POST release-readiness/{run_id}/override-requests {"override_recommendation":"NO_GO","reason":"~"}
QA_LEAD POST release-readiness/{run_id}/override-requests/{request_id}/approve
QA_LEAD POST release-readiness/{run_id}/override-requests/{request_id}/reject
QA_LEAD POST release-readiness/{run_id}/override-requests/{request_id}/withdraw
QA_LEAD POST releases {"name":"~"}
QA_LEAD PUT releases/{release_id} {"description":"~"}
ADMIN DELETE releases/{release_id} @release_id=release_b
QA_LEAD POST releases/sync {"source":"github"}
QA_LEAD POST releases/{release_id}/outcomes {"outcome":"incident","reason":"~"}
QA_LEAD POST releases/{release_id}/gate/evaluate
QA_LEAD POST releases/{release_id}/phases {"name":"~"}
QA_LEAD POST releases/{release_id}/phases/clone {"from_release_id":"@release","shift_to":"2027-03-01T00:00:00Z"} @release_id=release_b
QA_LEAD POST releases/{release_id}/phases/generate
QA_LEAD POST releases/{release_id}/phases/bulk {"phases":[{"name":"~"}]} @release_id=release_b
QA_LEAD PUT releases/{release_id}/phases/{phase_id} {"notes":"~"}
ADMIN DELETE releases/{release_id}/phases/{phase_id} @phase_id=phase_b
QA_LEAD POST releases/{release_id}/activate @release_id=release_b
QA_LEAD POST releases/{release_id}/phases/{phase_id}/gate/evaluate
QA_LEAD POST releases/{release_id}/test-runs {"test_run_id":"@run0"}
ADMIN DELETE releases/{release_id}/test-runs/{run_id}
QA_LEAD POST reports/email-trends {"recipient_emails":["x@example.com"]}
QA_LEAD POST reports/runs/{run_id}/share {"expiry_days":1}
QA_LEAD DELETE reports/share-links/{link_id}
VIEWER POST reports/email-consolidated {"projects":[{"project_id":"@project"},{"project_id":"@other_project"}]}
VIEWER POST runs/{run_id}/intelligence/refresh
VIEWER POST onboarding/{project_id}/detect
QA_ENGINEER POST onboarding/{project_id}/complete {"step_key":"connect_telemetry"}
QA_ENGINEER POST onboarding/{project_id}/skip {"step_key":"connect_telemetry"}
QA_ENGINEER POST onboarding/{project_id}/restore {"step_key":"connect_jira"}
VIEWER POST onboarding/track {"event_name":"~"}
QA_ENGINEER POST projects/{project_id}/flaky-coach/refresh
QA_ENGINEER POST test-management/cases/rag-retrieve {"query_text":"~"}
QA_ENGINEER POST test-management/cases/rag-generate {"prompt_text":"~","persist":true}
QA_ENGINEER POST test-management/batches/{batch_id}/accept
QA_ENGINEER POST test-management/batches/{batch_id}/cases/{case_id}/accept
QA_ENGINEER POST test-management/batches/{batch_id}/cases/{case_id}/reject
QA_ENGINEER POST test-management/cases/{case_id}/dismiss-stale
TESTER POST test-management/cases/bulk {"case_ids":["@case_b"],"action":"add_tags","tags":["~"]}
TESTER POST test-management/cases/{case_id}/restore {"version":1,"expected_version":2,"change_summary":"~"}
TESTER POST test-management/cases {"title":"~"}
TESTER PATCH test-management/cases/{case_id} {"expected_version":2,"description":"~"}
TESTER DELETE test-management/cases/{case_id} {"reason":"~"} @case_id=case_c
TESTER POST test-management/cases/{case_id}/request-review @case_id=case_b
TESTER POST test-management/cases/{case_id}/transition {"action":"request_review","expected_version":1,"notes":"~"} @case_id=case_c
QA_ENGINEER POST test-management/cases/{case_id}/review-action {"action":"request_changes","notes":"~"} @case_id=case_d
TESTER POST test-management/cases/{case_id}/comments {"content":"~"}
TESTER POST test-management/cases/import
TESTER POST test-management/cases/{case_id}/requirements {"requirement_key":"REQ-8","requirement_title":"~"}
TESTER DELETE test-management/cases/{case_id}/requirements/{requirement_link_id}
TESTER POST test-management/cases/ai-generate {"requirements":"~","persist":true}
TESTER POST test-management/cases/ai-requirements/async {"requirements":"~"}
TESTER POST test-management/cases/ai-generate/async {"requirements":"~","persist":true}
TESTER POST test-management/cases/{case_id}/ai-review
TESTER POST test-management/cases/ai-coverage {"requirements":"~"}
TESTER POST test-management/plans {"name":"~"}
TESTER PATCH test-management/plans/{plan_id} {"description":"~"}
TESTER POST test-management/plans/{plan_id}/items {"test_case_id":"@case_c"}
TESTER DELETE test-management/plans/{plan_id}/items/{item_id} @item_id=item_b
TESTER PATCH test-management/plans/{plan_id}/items/{item_id}/execute {"execution_status":"passed","execution_notes":"~"}
TESTER POST test-management/plans/ai-create {"plan_name":"~"}
TESTER POST test-management/plans/ai-create/async {"plan_name":"~"}
TESTER POST test-management/strategies/ai-generate {"project_context":"~","strategy_name":"~"}
TESTER POST test-management/strategies/ai-generate/async {"project_context":"~","strategy_name":"~"}
TESTER PUT test-management/strategies/{strategy_id} {"objective":"~"}
QA_LEAD PUT test-management/suite-owners/{suite_name} {"owner_user_id":null}
QA_ENGINEER PUT test-management/suite-reviews/by-run/{test_run_id}/{suite_name} {"state":"confirmed","note":"~"}
SELF POST me/data-export
ADMIN POST users/{user_id}/data-export
ADMIN POST users/{user_id}/erasure {"confirm_username":"no such name"}
LEFT POST me/erasure-request
LEFT POST me/erasure-request/withdraw
ADMIN POST users/erasure-requests/{erasure_request_id}/decline
ADMIN POST users {"email":"@mail","username":"@slug","role":"VIEWER"}
ADMIN PATCH users/{user_id} {"full_name":"~"}
ADMIN PATCH users/{user_id}/role {"role":"QA_LEAD"}
ADMIN PATCH users/{user_id}/status {"is_active":true}
ADMIN POST users/{user_id}/revoke-sessions
ADMIN POST users/invite {"email":"@mail","role":"VIEWER"}
ADMIN POST users/invitations/{invitation_id}/revoke
ADMIN POST users/invitations/{invitation_id}/resend
ADMIN POST users/{user_id}/password-reset-link
QA_LEAD POST projects/{project_id}/members {"user_id":"@newcomer","role":"VIEWER"}
QA_LEAD PATCH projects/{project_id}/members/{user_id} {"role":"TESTER"} @user_id=member
ADMIN DELETE projects/{project_id}/members/{user_id} @user_id=member
ADMIN POST keys {"name":"~","scopes":["project:read"],"expires_days":1}
OWN DELETE keys/{key_id}
QA_LEAD PUT projects/{project_id}/value-metrics/assumptions {"defect_filing_minutes":8}
ADMIN PUT projects/{project_id}/retention-policy {"runs_days":766}
ADMIN POST projects/{project_id}/retention-policy/preview
ADMIN POST projects/{project_id}/retention-policy/purge {"confirmation_name":"@project_name"}
ADMIN POST projects/{project_id}/deletion/preview {"older_than_days":3000}
ADMIN POST projects/{project_id}/deletion/execute {"job_id":"@deletion","confirmation_name":"@project_name"}
ADMIN POST projects/{project_id}/deletion/jobs/{job_id}/collect
ADMIN POST projects/{project_id}/deletion/jobs/{job_id}/acknowledge {"manifest_sha256":"@sha"}
QA_LEAD POST projects/{project_id}/retention-holds {"entity_type":"release","entity_id":"@release_b","reason":"~"}
ADMIN POST projects/{project_id}/retention-holds/{hold_id}/release {"reason":"~"}
ADMIN POST scim-tokens {"name":"~","expires_days":1}
ADMIN DELETE scim-tokens/{token_id}
ADMIN POST identity/retention/policy {"retention_days":3650,"observed_at":"2026-01-01T00:00:00Z","preview_hash":"@sha","confirmation":"no","reason":"~"}
ADMIN POST identity/retention/disable {"reason":"~"}
ADMIN POST identity/retention/holds {"reason":"~"}
ADMIN POST identity/retention/holds/{hold_id}/release {"reason":"~","confirmation":"no"}
ADMIN POST identity/retention/purge {"observed_at":"2026-01-01T00:00:00Z","preview_hash":"@sha","confirmation":"no","reason":"~"}
ADMIN POST release-gate-policies {"project_id":"@project","name":"~","rules":{}}
ADMIN PATCH release-gate-policies/{policy_id} {"description":"~"} @policy_id=policy_b
ADMIN DELETE release-gate-policies/{policy_id} @policy_id=policy_b
ADMIN POST release-gate-policies/{policy_id}/publish @policy_id=policy_b
ADMIN POST release-gate-policies/{policy_id}/deactivate
QA_LEAD POST release-gate-policies/simulate {"run_id":"@run1","policy_document":{}}
QA_LEAD POST projects/{project_id}/attribution-rules {"name":"~","match_field":"branch","match_pattern":"never","target_release_name":"~"}
QA_LEAD PUT projects/{project_id}/attribution-rules/{rule_id} {"name":"~"}
QA_LEAD DELETE projects/{project_id}/attribution-rules/{rule_id}
READ POST projects/{project_id}/attribution-rules/preview {"name":"~","match_field":"branch","match_pattern":"never","target_release_name":"~"}
QA_LEAD POST projects/{project_id}/ownership/rules {"match_type":"suite_name","match_pattern":"never","service_name":"~","team_name":"~"}
QA_LEAD PATCH projects/{project_id}/ownership/rules/{rule_id} {"service_name":"~"}
QA_LEAD DELETE projects/{project_id}/ownership/rules/{rule_id}
ADMIN POST projects/{project_id}/ownership/rules/bulk-import {"rules":[{"match_type":"suite_name","match_pattern":"never","service_name":"~","team_name":"~"}]}
QA_LEAD POST projects/{project_id}/ownership/codeowners/import {"source":"text","text":"/never @~\n"}
QA_LEAD PUT projects/{project_id}/ownership/source-roots {"roots":[{"prefix":"","root":"swept"}]}
READ POST projects/{project_id}/ownership/source-roots/preview {"roots":[{"prefix":"","root":"swept"}]}
QA_LEAD PUT projects/{project_id}/ownership/team-channels/{team_name} {"channel_type":"email","target":"@mail"}
QA_LEAD DELETE projects/{project_id}/ownership/team-channels/{team_name}
VIEWER POST saved-views {"name":"~","is_shared":true}
OWN PATCH saved-views/{view_id} {"name":"~"}
OWN DELETE saved-views/{view_id}
VIEWER POST digests/subscriptions {"name":"~"}
OWN PATCH digests/subscriptions/{sub_id} {"name":"~"}
OWN DELETE digests/subscriptions/{sub_id}
OWN POST digests/subscriptions/{sub_id}/pause
OWN POST digests/subscriptions/{sub_id}/resume
QA_LEAD POST integration-health/probe ?provider=github
ADMIN POST ai-eval/datasets {"name":"~","task_type":"classification"}
ADMIN POST ai-eval/datasets/from-feedback
ADMIN DELETE ai-eval/datasets/{dataset_id}
ADMIN POST ai-eval/runs/evaluate/{dataset_id}
ADMIN POST ai-eval/report-cycles {"corpus_version":"~"}
ADMIN POST ai-eval/pre-release-gate {"task_type":"classification"}
ADMIN POST ai-eval/agent-stack-release-gate {"change_id":"~","persist":false}
QA_LEAD POST ai-eval/tier-comparison {"agent_id":"agent.anomaly_detection.v1","capability":"classification","incumbent_tier":"llm","candidate_tier":"slm","persist":true}
QA_LEAD POST ai-eval/reviewer-quality {"persist":true,"auto_disable":false}
ADMIN POST ai-eval/baselines {"task_type":"classification"}
ADMIN POST ai-eval/golden-datasets/seed
QA_LEAD POST ai-eval/shadow-pairs/{shadow_pair_id}/label
READ POST memory/projects/{project_id}/recall {"error_signature":"~"}
ADMIN POST dev/seed
LEFT DELETE dev/seed
LEFT POST dev/seed/reset
QA_ENGINEER POST ingest {"build_number":"~","results":[{"test_name":"~","status":"PASSED"}],"run_ai":false}
QA_ENGINEER POST ingest/file {"build_number":"~"}
QA_ENGINEER POST ingest/uploads/{task_id}/retry
QA_ENGINEER POST ingest/uploads/{task_id}/cleanup
QA_ENGINEER POST knowledge-sources {"source_type":"external_url","title":"~","canonical_url":"@url"}
QA_ENGINEER PATCH knowledge-sources/{source_id} {"title":"~"}
QA_ENGINEER DELETE knowledge-sources/{source_id}
QA_ENGINEER POST knowledge-sources/{source_id}/sync
QA_ENGINEER POST knowledge-sources/connectors/test {"source_type":"external_url","params":{}}
ADMIN PUT knowledge-sources/governance/domain-allowlist "domains"
ADMIN PUT knowledge-sources/governance/confluence-spaces "spaces"
ADMIN POST feature-flags {"key":"@flag_key","description":"~","enabled_global":false}
ADMIN PATCH feature-flags/{key} {"description":"~"}
ADMIN DELETE feature-flags/{key}
ADMIN PUT projects/{project_id}/llm-quota {"included_usd":7655,"hard_cap_usd":9999}
QA_LEAD POST quarantine {"test_fingerprint":"@fresh","test_name":"~"}
QA_LEAD POST quarantine/promote-ready {"candidates":[{"request_id":"@quarantine_b","fingerprint":"~","status":"QUARANTINED","consecutive_passes":0}]}
QA_LEAD POST quarantine/{request_id}/approve {"notes":"~"}
QA_LEAD POST quarantine/{request_id}/reject {"notes":"~"}
QA_LEAD POST quarantine/{request_id}/release {"notes":"~"} @request_id=quarantine_b
QA_LEAD PUT projects/{project_id}/quarantine/policy {"sla_days":28}
LEFT POST compliance-packs/signing-keys/rotate
QA_LEAD POST releases/{release_id}/compliance-pack {"notes":"~"}
READ POST compliance-packs/{pack_id}/verify
ADMIN POST compliance-packs/{pack_id}/retire {"confirmation_id":"@pack","reason":"~"}
ADMIN DELETE compliance-packs/{pack_id}
QA_LEAD PUT projects/{project_id}/github-integration {"repo_owner":"swept","repo_name":"swept"}
QA_LEAD DELETE projects/{project_id}/github-integration
QA_LEAD POST projects/{project_id}/github-integration/test
ADMIN PUT settings/github-app
ADMIN POST github/app/setup-callback {"installation_id":1,"state":"no such state"}
ADMIN PUT sso/scim-groups/{group_id}/mappings
QA_LEAD PUT projects/{project_id}/integrations/gitlab {"enabled":false,"project_path":"swept/repo"}
QA_LEAD POST projects/{project_id}/integrations/gitlab/test
QA_LEAD POST webhooks {"name":"~","target_url":"@url","events":["run.completed"]}
QA_LEAD PATCH webhooks/{subscription_id} {"name":"~","target_url":"@url","events":["run.completed"]}
QA_LEAD DELETE webhooks/{subscription_id}
QA_LEAD POST webhooks/{subscription_id}/test
QA_LEAD POST webhooks/{subscription_id}/deliveries/{delivery_id}/replay
QA_ENGINEER POST suites {"name":"~"}
QA_ENGINEER PATCH suites/{suite_id} {"description":"~"}
QA_ENGINEER DELETE suites/{suite_id} @suite_id=suite_b
QA_ENGINEER POST suites/{suite_id}/set-default
QA_ENGINEER POST canonical-test-cases/{canonical_id}/promote
QA_ENGINEER DELETE canonical-test-cases/{canonical_id}/managed-link {"reason":"~"}
QA_ENGINEER POST canonical-test-cases/{canonical_id}/confirm-retirement {"reason":"~"}
QA_ENGINEER POST canonical-test-cases/{canonical_id}/link {"test_suite_id":"@suite"}
QA_ENGINEER POST canonical-test-cases/bulk-link {"target_test_suite_id":"@suite","canonical_ids":["@canonical"]}
QA_LEAD PUT me/assigned-failures/{test_case_id}/reassign {"new_assignee_user_id":"@engineer"}
QA_ENGINEER PUT me/assigned-failures/{test_case_id}/triage {"status":"REVIEWED_APPROVED","notes":"~"}
QA_ENGINEER PUT test-cases/{test_case_id}/review {"state":"reviewed","note":"~"}
QA_ENGINEER DELETE test-cases/{test_case_id}/review @test_case_id=test_b
VIEWER POST reports/summary/exports ?format=xlsx&background=true
VIEWER POST reports/summary/exports/{export_id}/retry
QA_ENGINEER POST projects/{project_id}/duplicate-candidates/detect
QA_ENGINEER POST projects/{project_id}/duplicate-candidates/{candidate_id}/dismiss
QA_ENGINEER POST projects/{project_id}/duplicate-candidates/{candidate_id}/merge {"candidate_id":"@candidate","keep_case_id":"@kept_case"}
QA_ENGINEER POST projects/{project_id}/defects/jira {"fingerprint":"@fingerprint","target":"webhook","extra_comment":"~"}
QA_ENGINEER PATCH projects/{project_id}/defects/{defect_id} {"owner_team":"~"} @defect_id=defect_b
QA_ENGINEER POST projects/{project_id}/systemic-clusters/{membership_key}/epic
QA_ENGINEER POST runs/{run_id}/investigations
QA_ENGINEER POST investigations/{investigation_id}/cancel
QA_LEAD PUT projects/{project_id}/agent-policies/{agent_id}
QA_LEAD PATCH projects/{project_id}/agent-actions/{action_id}
ADMIN POST agent-principals {"name":"~","purpose":"~","sponsor_user_id":"@lead","project_ids":["@project"]}
LEFT POST agent-principals/revoke-all
ADMIN PATCH agent-principals/{agent_id} {"purpose":"~"}
OWN POST agent-principals/{agent_id}/revoke {"reason":"~"}
OWN POST agent-principals/{agent_id}/keys {"scopes":["project:read"],"name":"~"}
QA_ENGINEER POST reviews/{review_id}/accept
QA_ENGINEER POST reviews/{review_id}/reject {"reason_code":"other","notes":"~"}
QA_LEAD PUT projects/{project_id}/fixer/config
QA_ENGINEER POST projects/{project_id}/fixer/run
QA_LEAD POST projects/{project_id}/classification-hints {"match_field":"test_name","pattern":"never ever","category":"PRODUCT_BUG","note":"~"}
QA_LEAD PATCH projects/{project_id}/classification-hints/{hint_id} {"note":"~"}
QA_LEAD DELETE projects/{project_id}/classification-hints/{hint_id}
QA_ENGINEER POST projects/{project_id}/timeline-notes {"starts_on":"2026-01-16","text":"~"}
QA_LEAD PATCH projects/{project_id}/timeline-notes/{note_id} {"text":"~"}
QA_LEAD DELETE projects/{project_id}/timeline-notes/{note_id}
QA_ENGINEER POST projects/{project_id}/insights/{insight_id}/dismiss
QA_LEAD POST projects/{project_id}/run-cadences {"suite_name":"@second_suite","mode":"weekly","weekdays":["tue"],"expected_by":"08:00","timezone":"UTC"}
QA_LEAD PATCH projects/{project_id}/run-cadences/{cadence_id} {"grace_minutes":61}
QA_LEAD DELETE projects/{project_id}/run-cadences/{cadence_id}
QA_LEAD POST projects/{project_id}/run-cadences/{cadence_id}/pause {"until":"@soon","reason":"~"}
QA_LEAD POST projects/{project_id}/run-cadences/{cadence_id}/resume
QA_LEAD POST debug/generate-test-run
"""
#: Calls that are not made at all: if a defect let one through, it would harm more than project A.
LEFT_OUT = {
    "admin/maintenance/suite-membership-cutover": "switches how the whole instance stores suites, for good",
    "dev/seed": "would remove the demo data of the whole instance",
    "dev/seed/reset": "would replace the demo data of the whole instance",
    "compliance-packs/signing-keys/rotate": "would replace the signing key of the whole instance",
    "agent-principals/revoke-all": "would stop every agent of the instance",
    "auth/first-time-reset": "sets the caller's own password",
    "auth/logout": "would sign the caller out",
    "auth/change-password": "would change the caller's own password",
    "auth/mfa/disable": "changes the caller's own sign-in",
    "auth/mfa/recovery-codes": "changes the caller's own sign-in",
    "me/erasure-request": "would ask for the caller's own erasure",
    "me/erasure-request/withdraw": "takes back a request for the caller's own erasure",
}
LINE = re.compile(r"(\w+) (\w+) (\S+)(?: (?![@?])(.+?))?((?: @\w+=\w+)*)(?: \?(\S+))?$")


def parsed():
    lines = {}
    for line in TABLE.strip().splitlines():
        role, method, path, body, places, query = LINE.match(line).groups()
        full = path if path.startswith("/") else "/api/v1/" + path
        lines[f"{method} {full}"] = {
            "role": role,
            "body": json.loads(body) if body else None,
            "places": dict(place[1:].split("=") for place in places.split()),
            "query": dict(pair.split("=") for pair in query.split("&")) if query else {},
        }
    return lines


def wanted_values(filled):
    """What the "@names" of the table stand for beside the IDs of the project's objects."""
    fresh = mark()
    return {
        "uuid": str(uuid.uuid4()),
        "sha": hashlib.sha256(fresh.encode()).hexdigest(),
        "slug": "sweep-" + fresh,
        "mail": f"sweep-{fresh}@example.com",
        "url": f"{NOWHERE}/sweep-{fresh}",
        "flag_key": "server_test_" + fresh,
        "project_name": filled.text("project"),
        "fresh": fresh + "0003",
        "soon": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
        "newcomer": filled.newcomer,
        "member": filled.member,
        "engineer": filled.engineer,
        "kept_case": filled.o.get("kept_case"),
        "second_suite": filled.same("second suite"),
        "new_workflow": "wf.sweep" + fresh,
        "live_test": filled.same("live 1"),
        "test_name": filled.same("test 1"),
        "fingerprint": filled.fingerprint,
        "lead": filled.lead.id,
        "other_project": filled.other_project,
    }


def filled_in(value, text, given):
    """A body of the table with its placeholders replaced."""
    if isinstance(value, dict):
        return {name: filled_in(one, text, given) for name, one in value.items()}
    if isinstance(value, list):
        return [filled_in(one, text, given) for one in value]
    if isinstance(value, str) and value.startswith("@") and len(value) > 1 and " " not in value:
        if given.get(value[1:]) is None:
            raise LookupError(value[1:])
        return given[value[1:]]
    return value.replace("~", text) if isinstance(value, str) else value


def call_of(route, line, filled, text):
    """The request that a line of the table stands for, on the objects of a project."""
    path = path_for(route, filled, line["places"])
    fresh, sent = wanted_values(filled), {}
    given = {
        **{name: value for name, value in filled.o.items() if value},
        **{name: value for name, value in fresh.items() if value},
    }
    fields = schema_of(route).get("properties", {})
    body = line["body"]
    body = special_body(body, filled, text) if isinstance(body, str) else filled_in(body, text, given)
    if "project_id" in fields and "project_id" not in (body or {}):
        body = {**(body or {}), "project_id": filled.o["project"]}
    params = dict(line["query"])
    for name, required in names_in_query(route).items():
        if name == "project_id" or required and name not in params:
            params[name] = value_of(filled, IN_QUERY.get(name, name))
    if "multipart/form-data" in route["body"]:
        sent = {"data": body, "files": {"file": upload(route, text)}}
    elif body is not None:
        sent = {"json": body}
    if route["path"].endswith("/agent-configs/{agent_id}"):
        sent["headers"] = {"If-Match": str(filled.o.get("config_version", "1"))}
    if any(p["name"] == "X-MCP-Write-Approval" and p.get("required") for p in route["params"]):
        sent["headers"] = {"X-MCP-Write-Approval": given["uuid"]}
    return {"method": route["method"], "url": path, "params": params, **sent}


def upload(route, text):
    """A small file of the kind that the route takes."""
    if route["path"].endswith("/cases/import"):
        return "cases.csv", f"title,description\n{text},{text}\n".encode()
    if route["path"].endswith("/generate"):
        return "plan.md", f"# {text}\n".encode()
    return "junit.xml", f'<testsuite name="s" tests="1"><testcase classname="c" name="{text}"/></testsuite>'.encode()


def special_body(name, filled, text):
    if name == "workflow":
        return {**filled.o["workflow_definition"], "name": text}
    if name == "new_workflow":
        return {**filled.o["workflow_definition"], "name": text, "workflow_id": "wf.sweep" + mark()}
    return {
        "smtp": {"enabled": False, "host": "localhost", "from_address": "sweep@example.com"},
        "domains": {"domains": []},
        "spaces": {"default": [], "projects": {}},
        "agent_config": {
            "agent_id": AGENT,
            "timeout_seconds": 58,
            "retry": {"max_attempts": 5, "base_seconds": 30, "cap_seconds": 600},
        },
    }[name]


LINES = parsed()
CHANGES = [route for route in ROUTES if route["method"] != "GET"]
RANKS = ("VIEWER", "TESTER", "QA_ENGINEER", "QA_LEAD", "ADMIN")
IN_PROJECT = {"VIEWER": "viewer", "TESTER": "tester", "QA_ENGINEER": "QA engineer", "QA_LEAD": "QA lead"}
#: Not in the project, or not with this key. An administrator owns the key of B and the read-only key. The "own" keys belong
#: to the lead of A, who made everything in it.
FROM_OUTSIDE = ("outsider", "key of B", "own key of B")
READ_ONLY = ("read-only key", "own read-only key")
#: Refused elsewhere, but admitted here by the public text or by what the call means.
ADMITTED = {
    ("POST runs/compare/report", "job roles"): "release managers and developers may, says the guide",
    ("POST stream/ingest", "own key of B"): "the run_id is a name of the sender's own choice inside project B",
    ("POST agents/pipelines/bulk-trigger", "QA lead who is a viewer here"): "answers 202 with the run under not_found",
    ("POST agents/pipelines/bulk-trigger", "outsider"): "answers 202 with the run under not_found",
    ("POST agents/pipelines/bulk-trigger", "own key of B"): "answers 202 with the run under not_found",
}


class Try(NamedTuple):
    route: dict
    who: str
    call: dict
    mark: str
    spare: bool


def unknown(route, world):
    """A line for a route that came after the table. Whoever may use it, nobody outside project A may use it on A."""
    known = (
        sources_of(route)
        or "project_id" in schema_of(route).get("properties", {})
        or "project_id" in names_in_query(route)
    )
    return {
        "role": "UNKNOWN" if known else "OPEN",
        "places": {},
        "query": {},
        "body": made_up(schema_of(route), "") if route["body"] else None,
    }


def made_up(schema, name):
    """The smallest body that a schema asks for. "~" and "@name" stand for what they stand for in the table."""
    if "$ref" in schema or "anyOf" in schema:
        schema = schema_of({"body": {"": {"schema": schema}}})
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {one: made_up(schema.get("properties", {}).get(one, {}), one) for one in schema.get("required", ())}
    if kind == "array":
        return [made_up(schema.get("items", {}), name)]
    if kind in ("integer", "number"):
        return max(int(schema.get("minimum", 1)), 1)
    if kind == "boolean":
        return False
    if name in IN_QUERY or schema.get("format") == "uuid":
        return "@" + IN_QUERY.get(name, name.removesuffix("_id"))
    return {"date-time": "2026-01-15T00:00:00Z", "date": "2026-01-15"}.get(schema.get("format"), "~")


def about_a(world, call):
    """Whether a call names project A or anything in it."""
    text = json.dumps({name: str(value) for name, value in call.items()})
    return (
        world.a.o["project"] in text
        or world.a.word in text
        or any(value in text for value in world.a.o.values() if isinstance(value, str) and len(value) > 20)
    )


def callers(world, line, call):
    """Everybody who must be refused, and whether that caller is spare: a role further below than another one that is tried."""
    role = line["role"]
    if role == "SELF":
        return {"own read-only key": False}
    if role == "OWN":
        return dict.fromkeys(
            (
                "viewer",
                "QA engineer",
                "viewer who is administrator here",
                "outsider",
                "own key of B",
                "own read-only key",
            ),
            False,
        )
    if role in ("READ", "UNKNOWN"):
        return dict.fromkeys(("outsider", "own key of B"), False)
    if role == "VIEWER":
        return dict.fromkeys(("outsider", "own key of B", "own read-only key"), False)
    lower = [IN_PROJECT[rank] for rank in RANKS[: RANKS.index(role)]]
    who = {
        **dict.fromkeys((*lower, "job roles"), True),
        lower[-1]: False,
        "viewer who is administrator here": False,
        "read-only key" if role == "ADMIN" else "own read-only key": False,
    }
    if about_a(world, call):
        who |= dict.fromkeys(("outsider", "key of B" if role == "ADMIN" else "own key of B"), False)
        if role != "ADMIN":
            who["QA lead who is a viewer here"] = False
    return who


def tries(world, route, keep):
    """The calls on a route that must be refused, each with a text of its own."""
    line = LINES.get(f"{route['method']} {route['path']}") or unknown(route, world)
    if line["role"] in ("OPEN", "LEFT") or route["path"].removeprefix("/api/v1/") in LEFT_OUT:
        return []
    found = []
    for who, spare in callers(world, line, call_of(route, line, world.a, "none")).items():
        if keep(route, line, who) and (name_of(route), who) not in ADMITTED:
            mark = world.next_mark(name_of(route), who)
            found.append(Try(route, who, call_of(route, line, world.a, mark), mark, spare))
    return found


def attempt(world, one):
    answer = sent(world.writers[one.who], **one.call)
    return one, answer.status_code, answer.text


def ruling(world, one, status, text):
    """ "fine", "not checked", or what is wrong with the answer to a call that must be refused."""
    shown = marks_in(world, text, one.call) if one.who in FROM_OUTSIDE else []
    if shown:
        return "shows " + ", ".join(shown[:3])
    if absent(status, text):
        return "not checked"
    if (
        status in FINE
        and one.route["method"] == "POST"
        and not sources_of(one.route)
        and f"POST {one.route['path']}" not in LINES
    ):
        return "not checked"  # An unknown POST that may only read, and shows nothing of A.
    return "fine" if status in REFUSED else f"answered {status}" if status in FINE else "not checked"


def write_sweep(world, keep):
    """Make every call that must be refused. Gives (try, status, ruling) for each and the routes without a call."""
    done, gaps = in_two_goes(
        world,
        CHANGES,
        lambda route: [(one.spare, lambda one=one: attempt(world, one)) for one in tries(world, route, keep)],
    )
    return [(one, status, ruling(world, one, status, text)) for one, status, text in done], gaps


def let_through(results):
    """Breaches in a few words: each route with those who got through."""
    wrong = {}
    for one, _, found in results:
        if found not in ("fine", "not checked"):
            wrong.setdefault((name_of(one.route), found), []).append(one.who)
    return [f"{route} {found} to {', '.join(who[:3])}" for (route, found), who in wrong.items()]


#: What is read before and after: by the lead of A, and by the administrator.
KEPT = """
projects/{project_id} projects/{project_id}/members releases/{release_id} releases suites test-management/cases test-management/cases/{case_id}
test-management/cases/{case_id}/comments test-management/cases/{case_id}/requirements test-management/plans/{plan_id} test-management/plans/{plan_id}/items
test-management/plans test-management/strategies projects/{project_id}/retention-policy projects/{project_id}/retention-holds projects/{project_id}/classification-hints
projects/{project_id}/timeline-notes projects/{project_id}/run-cadences quarantine projects/{project_id}/quarantine/policy webhooks projects/{project_id}/ownership/rules
projects/{project_id}/ownership/source-roots projects/{project_id}/ownership/team-channels projects/{project_id}/github-integration projects/{project_id}/integrations/gitlab
projects/{project_id}/attribution-rules projects/{project_id}/agent-configs/{agent_id} projects/{project_id}/workflows projects/{project_id}/llm-quota
projects/{project_id}/value-metrics/assumptions notifications/projects/{project_id}/transition-policy notifications/projects/{project_id}/email-report-roles
saved-views digests/subscriptions notifications/preferences keys release-gate-policies runs/{run_id} agents/active-runs/{run_id} runs analytics/defects
projects/{project_id}/reviews compliance-packs knowledge-sources canonical-test-cases chat/sessions projects/{project_id}/duplicate-candidates
test-management/suite-owners reports/runs/{run_id}/share-links onboarding/{project_id}/status auth/me agent-principals/{agent_id}
""".split()
KEPT_BY_ADMIN = """
settings/smtp settings/ai settings/integrations settings/storage settings/flags settings/mfa-policy settings/retention-defaults settings/review-gate
settings/scim-delete-action feature-flags scim-tokens sso/configs users ai-eval/datasets ai-eval/baselines users/{user_id}
knowledge-sources/governance/domain-allowlist knowledge-sources/governance/confluence-spaces identity/retention/policy
""".split()
#: Readings that the server's own work goes on adding to. Here only what vanished counts.
GROWING = (
    "projects/{project_id}/reviews",
    "projects/{project_id}/duplicate-candidates",
    "analytics/defects",
    "runs",
    "runs/{run_id}",
    "canonical-test-cases",
    "compliance-packs",
)
#: The live run ends by itself at some time. While it is there its counts stay.
LIVE = "agents/active-runs/{run_id}"
#: Settings that are figures. Elsewhere figures may move by themselves.
FIGURES = (
    "quarantine/policy",
    "llm-quota",
    "assumptions",
    "retention-policy",
    "transition-policy",
    "run-cadences",
    "agent-configs/{agent_id}",
)
#: Fields that the server changes by itself.
MOVING = re.compile(
    r"(_at|as_of|_ago|_seconds|age|last_\w+|checked|usage\w*|used\w*|progress|status_text|next_\w+|score)$"
)


def facts(name, value, at=""):
    """What must stay as it is in a reading: its texts and choices, its figures if it is a setting, or just its IDs."""
    if isinstance(value, dict):
        return [
            fact
            for key, one in value.items()
            if name.endswith(FIGURES) or not MOVING.search(key)
            for fact in facts(name, one, f"{at}.{key}")
        ]
    if isinstance(value, list):
        return [fact for one in value for fact in facts(name, one, at)]
    if name in GROWING:
        return [value] if at.endswith(".id") else []
    if name == LIVE:
        return [(at, value)] if at in (".total", ".passed", ".failed") else []
    if (
        isinstance(value, bool)
        or value is None
        or isinstance(value, str)
        and not WHEN.match(value)
        or name.endswith(FIGURES)
        and not isinstance(value, str)
    ):
        return [(at, value)]
    return []


def snapshot(world, names=(*KEPT, *KEPT_BY_ADMIN)):
    """What the lead of A and the administrator read now: {route: (status, content)} and all of it as one text."""
    known = {name_of(route): route for route in READS}

    def look(name, http):
        route = known.get("GET " + name)
        try:
            call = (
                {
                    "method": "GET",
                    "url": path_for(route, world.a),
                    "params": query_for(route, world.a, world.a.o["project"], False),
                }
                if route
                else None
            )
        except LookupError:
            call = None
        if not call:
            return name, 0, None, ""
        answer = sent(http, **call)
        return name, answer.status_code, facts(name, answer.json()) if answer.status_code == 200 else None, answer.text

    seen = many([lambda name=name: look(name, (world.lead if name in KEPT else world.admin).http) for name in names])
    return {name: (status, content) for name, status, content, _ in seen}, "\n".join(text for *_, text in seen)


def moved(name, was, held, status, holds):
    """Whether a reading of project A lost or changed what only a call could take or change."""
    if was != 200 or status not in (200, *REFUSED) or name == LIVE and status != 200:
        return False
    return status != 200 or bool(set(held) - set(holds)) if name in GROWING else (was, held) != (status, holds)


def left_behind(world, before, after, text):
    """The calls whose text is found afterwards, and the readings of project A that are not as before."""
    marks = sorted({world.marks[int(n)] for n in re.findall(f"zq{world.tag}n(\\d+)q", text)})
    changed = sorted(name for name in KEPT if name in after and moved(name, *before[name], *after[name]))
    return [f"{route} as {who} left its text" for route, who in marks] + [
        f"{name} reads differently" for name in changed
    ]
