"""The routes that could be read when the sweeps were written: fewer than four in five of them is no measurement."""

READ_TODAY = """
/ /health/details /health/ingestion /health/live /health/ready /health/version activity/event-types activity/mine admin/dlq admin/maintenance/dlq
admin/maintenance/suite-membership-parity agent-principals agent-principals/{agent_id} agents/active-runs agents/active-runs/{run_id} agents/catalog
agents/catalog/{agent_id} agents/event-log/health agents/invocations/{invocation_id} agents/pipelines agents/runs/{run_id}/pipeline-status
agents/runs/{run_id}/summary ai-eval/agent-stack-release-gate/runs ai-eval/baselines ai-eval/candidate-options ai-eval/dashboard ai-eval/datasets
ai-eval/drift ai-eval/label-health ai-eval/report-cycles ai-eval/report-cycles/readiness ai-eval/reviewer-quality/runs ai-eval/runs
ai-eval/shadow-pairs ai-eval/tier-comparison/runs analytics/ai-summary analytics/chart-data analytics/coverage analytics/coverage-map
analytics/coverage/history analytics/coverage/untagged-tests analytics/defects analytics/defects/escape-rate analytics/defects/trend
analytics/execution-metrics analytics/execution-metrics.csv analytics/execution/suite-history analytics/failure-categories analytics/failure-groups
analytics/flake-load analytics/flaky-scores analytics/flaky-tests analytics/heatmap analytics/kind-evidence analytics/suite-detail
analytics/systemic-clusters analytics/test-scatter analytics/time-to-fix analytics/top-failing analytics/trend-summary
analyze/{test_case_id}/triage-evidence audit-dashboard/categories audit-dashboard/events audit-dashboard/export
audit-dashboard/observability/{project_id} auth/me auth/me/dismissals auth/mfa/status auth/options auth/sessions auth/users billing/overview
canonical-test-cases canonical-test-cases/orphaned chat/run-summaries chat/sessions compliance-packs compliance-packs/signing-keys
compliance-packs/{pack_id}/download deep-investigate/defects/pending-review deep-investigate/history deep-investigate/{run_id}/clusters
deep-investigate/{run_id}/clusters/ranked deep-investigate/{run_id}/estimate deep-investigate/{run_id}/findings deep-investigate/{run_id}/pre-scan
dev/seed/status digests/preview digests/subscriptions feature-flags feedback/stats identity/events identity/retention/policy
identity/retention/preview identity/sync-status ingest/uploads/{task_id} integration-health/history/{provider} integration-health/status
integration-health/trends keys knowledge-sources/governance/confluence-spaces me/assigned-failures me/assigned-failures/count
me/assigned-failures/{test_case_id}/reassign-options me/data-exports me/erasure-request me/permissions memory/projects/{project_id}
memory/projects/{project_id}/recall memory/runs/{run_id}/timeline metrics/detection-timing metrics/flaky-readiness metrics/summary
metrics/tia-readiness metrics/trends notifications/history notifications/history/unread-count notifications/preferences
notifications/projects/{project_id}/email-report-content notifications/projects/{project_id}/email-report-roles
notifications/projects/{project_id}/transition-policy onboarding/events onboarding/{project_id}/status performance/budgets performance/observed
performance/search-config performance/slow-queries project-imports projects projects/{project_id} projects/{project_id}/activity
projects/{project_id}/activity/export projects/{project_id}/activity/stream projects/{project_id}/agent-actions projects/{project_id}/agent-configs
projects/{project_id}/agent-configs/{agent_id} projects/{project_id}/agent-policies projects/{project_id}/agent-runs
projects/{project_id}/attribution-rules projects/{project_id}/attribution-rules/fields projects/{project_id}/attribution-rules/preview
projects/{project_id}/classification-hints projects/{project_id}/classification-hints/preview projects/{project_id}/data-jobs
projects/{project_id}/defects/jira/metadata projects/{project_id}/deletion/jobs projects/{project_id}/deletion/preview
projects/{project_id}/duplicate-candidates projects/{project_id}/export-estimate projects/{project_id}/fixer/attempts
projects/{project_id}/fixer/config projects/{project_id}/flaky-coach projects/{project_id}/insights projects/{project_id}/integrations/gitlab
projects/{project_id}/investigations projects/{project_id}/llm-usage projects/{project_id}/llm-usage/history projects/{project_id}/members
projects/{project_id}/ownership/codeowners/coverage projects/{project_id}/ownership/rules projects/{project_id}/ownership/rules/export
projects/{project_id}/ownership/source-roots projects/{project_id}/ownership/source-roots/preview projects/{project_id}/ownership/team-channels
projects/{project_id}/quarantine/manifest projects/{project_id}/quarantine/policy projects/{project_id}/reports/analysis
projects/{project_id}/retention-holds projects/{project_id}/retention-policy projects/{project_id}/retention-policy/preview
projects/{project_id}/reviews projects/{project_id}/run-cadences projects/{project_id}/run-cadences/status projects/{project_id}/storage
projects/{project_id}/systemic-clusters/epics projects/{project_id}/timeline-notes projects/{project_id}/value-metrics/assumptions
projects/{project_id}/workflows projects/{project_id}/workflows/defaults quarantine quarantine/stats quarantine/{request_id} release-gate-policies
release-gate-policies/effective/{project_id} release-gate-policies/history/{project_id} release-gate-policies/system-history
release-gate-policies/{policy_id} release-readiness/{run_id} release-readiness/{run_id}/override-requests releases releases/portfolio-trend
releases/schedule.csv releases/schedule.ics releases/{release_id} releases/{release_id}/compliance-packs releases/{release_id}/gate
releases/{release_id}/gate/baseline releases/{release_id}/gate/evidence releases/{release_id}/phases/gate reports/email-trends/availability
reports/runs/{run_id}/evidence-bundle reports/runs/{run_id}/pdf reports/runs/{run_id}/share-links reports/summary reports/summary/exports
reports/summary/pdf reports/summary/xlsx reports/trends/pdf runs runs/ai-verdicts runs/branches runs/compare/report runs/failed-ids
runs/failure-signatures runs/{run_id} runs/{run_id}/ai-compare runs/{run_id}/ai-history runs/{run_id}/ai-history/export runs/{run_id}/attribution
runs/{run_id}/commit-range runs/{run_id}/decision-reports runs/{run_id}/decision-trail runs/{run_id}/downstream-status
runs/{run_id}/duration-regressions runs/{run_id}/export runs/{run_id}/intelligence runs/{run_id}/likely-affected-tests
runs/{run_id}/observability-timeline runs/{run_id}/previous runs/{run_id}/regression-diff runs/{run_id}/step-flips runs/{run_id}/summary
runs/{run_id}/suspects runs/{run_id}/test-health runs/{run_id}/tests runs/{run_id}/tests/{test_id} runs/{run_id}/tests/{test_id}/ai-history
runs/{run_id}/tests/{test_id}/history runs/{run_id}/tests/{test_id}/http-exchanges runs/{run_id}/tests/{test_id}/rich-detail
runs/{run_id}/tests/{test_id}/step-flips runs/{run_id}/tests/{test_id}/steps runs/{run_id}/timing runs/{run_id}/timing.csv saved-views
saved-views/{view_id} scim-tokens scoring-model sdk sdk/cli/info search search/entity-counts search/global search/index-status search/recent
search/similar/{test_case_id} search/suggested search/usage settings/ai settings/ai/embedding-index settings/ai/ml/status settings/ai/mode
settings/ai/model-status settings/audit-log settings/flags settings/github-app settings/integrations settings/integrations/health settings/mfa-policy
settings/retention-defaults settings/retention-defaults/enable-preview settings/review-gate settings/scim-delete-action settings/secret-providers
settings/security-posture settings/smtp settings/storage shared/reports/{token} sso/configs sso/metadata sso/scim-groups sso/status stream/active
stream/sessions/{session_id} stream/sse/{project_id} suites test-cases/{test_case_id}/review test-management/audit test-management/audit/export
test-management/cases test-management/cases/evidence-gaps test-management/cases/export/excel test-management/cases/export/v2
test-management/cases/needs-review test-management/cases/stale test-management/cases/{case_id} test-management/cases/{case_id}/allowed-transitions
test-management/cases/{case_id}/citations test-management/cases/{case_id}/comments test-management/cases/{case_id}/history
test-management/cases/{case_id}/requirements test-management/cases/{case_id}/reviews test-management/cases/{case_id}/timeline test-management/health
test-management/plans test-management/plans/{plan_id} test-management/plans/{plan_id}/export/pdf test-management/plans/{plan_id}/export/word
test-management/plans/{plan_id}/items test-management/rag/status test-management/strategies test-management/suite-owners test-management/suite-reviews
test-management/suite-reviews/by-run/{test_run_id} test-management/suites test-management/suites/{suite_name}/cases
test-management/suites/{suite_name}/changes test-management/suites/{suite_name}/deleted test-management/suites/{suite_name}/membership
test-management/suites/{suite_name}/trend test-management/traceability/gaps training/status users users/erasure-requests users/invitations
users/{user_id} users/{user_id}/access-audit users/{user_id}/data-jobs users/{user_id}/erasure-preview users/{user_id}/memberships value-metrics
value-metrics/by-team value-metrics/export value-metrics/methodology webhooks webhooks/events
""".split()

# Those of them that name a run, a test, a suite, a branch or a build of the project that is asked for.
NAMING_TODAY = """
activity/mine agents/active-runs agents/runs/{run_id}/summary analytics/chart-data analytics/coverage analytics/coverage-map
analytics/execution-metrics analytics/execution-metrics.csv analytics/failure-groups analytics/flaky-tests analytics/heatmap analytics/test-scatter
analytics/top-failing analyze/{test_case_id}/triage-evidence canonical-test-cases chat/run-summaries deep-investigate/{run_id}/estimate
deep-investigate/{run_id}/pre-scan me/assigned-failures/{test_case_id}/reassign-options projects/{project_id}/activity
projects/{project_id}/activity/export projects/{project_id}/flaky-coach release-readiness/{run_id} reports/runs/{run_id}/evidence-bundle
reports/runs/{run_id}/pdf reports/summary runs runs/ai-verdicts runs/branches runs/compare runs/compare/advisory runs/compare/latest runs/failed-ids
runs/failure-signatures runs/{run_id} runs/{run_id}/ai-compare runs/{run_id}/ai-history runs/{run_id}/ai-history/export runs/{run_id}/attribution
runs/{run_id}/commit-range runs/{run_id}/decision-trail runs/{run_id}/downstream-status runs/{run_id}/duration-regressions runs/{run_id}/export
runs/{run_id}/intelligence runs/{run_id}/likely-affected-tests runs/{run_id}/observability-timeline runs/{run_id}/previous
runs/{run_id}/regression-diff runs/{run_id}/step-flips runs/{run_id}/summary runs/{run_id}/suspects runs/{run_id}/test-health runs/{run_id}/tests
runs/{run_id}/tests/{test_id} runs/{run_id}/tests/{test_id}/ai-history runs/{run_id}/tests/{test_id}/history runs/{run_id}/tests/{test_id}/rich-detail
runs/{run_id}/tests/{test_id}/step-flips runs/{run_id}/tests/{test_id}/steps runs/{run_id}/timing runs/{run_id}/timing.csv search search/global
search/similar/{test_case_id} search/suggested stream/active suites test-management/audit test-management/audit/export test-management/suite-owners
test-management/suites test-management/suites/{suite_name}/cases test-management/suites/{suite_name}/changes
test-management/suites/{suite_name}/membership test-management/suites/{suite_name}/trend
""".split()
