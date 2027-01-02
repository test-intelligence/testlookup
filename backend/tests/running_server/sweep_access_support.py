"""One project filled with everything the API can make, and readers and writers for whole-API sweeps."""

import re
import zlib
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx
from api_client import SERVER, SetupFailed, Wire, day_before, expect
from api_routes import SCHEMAS
from roles_support import Cast, mark, soon

FINE = (200, 201, 202, 204)
DAY = day_before(300)
#: A public address that nothing answers on: the old relays between IPv4 and IPv6. Nothing is sent to it.
NOWHERE = "https://192.88.99.1"
AGENT = "agent.anomaly_detection.v1"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def many(jobs, threads=6):
    """Run callables at once, six at a time."""
    with ThreadPoolExecutor(threads) as pool:
        return [job.result() for job in [pool.submit(job) for job in jobs]]


def sent(http, **call):
    """One request, sent again if the server closed the connection before it read it."""
    if call["url"].startswith("/"):
        call["url"] = SERVER + call["url"]
    try:
        return http.request(**call)
    except httpx.TransportError:
        return http.request(**call)


class Filled:
    """A project and one of everything in it. ``o`` holds IDs by name.

    ``word`` is in every text that only this project holds; ``shared`` is in the names of
    tests, suites and branches, which a second project may use as well.
    """

    def __init__(self, cast, lead, word, shared):
        self.cast, self.lead, self.admin, self.word, self.shared = cast, lead, cast.admin, word, shared
        self.o, self.problems, self.fingerprint = {}, {}, None
        self.suite = self.same("suite")

    def text(self, what):
        return f"{self.word} {what}"

    def same(self, what):
        return f"{self.shared} {what}"

    def make(self, key, method, path, body=None, by=None, take="id", headers=None, **params):
        """One change; what it answered is kept under ``key``. Trouble is noted, not raised."""
        for _ in range(2):
            answer = sent((by or self.lead).http, method=method, url=path, json=body, params=params, headers=headers)
            if answer.status_code != 500:
                break
        if answer.status_code not in FINE:
            self.problems[key] = f"{method} {path.split('?')[0]} {answer.status_code} {answer.text[:300]}"
            return None
        found = answer.json() if answer.content else {}
        if take and isinstance(found, dict):
            if found.get(take):
                self.o[key] = found[take]
            else:
                self.problems[key] = f"{method} {path} answered no {take} but {sorted(found)}"
        return found

    def fill(self):
        w, o = self.word, self.o
        o["project"] = self.cast.project(self.lead, self.text("project"))
        p = o["project"]
        self.make(
            "project_text",
            "PUT",
            "projects/" + p,
            {
                "description": self.text("description"),
                "splunk_index": w + "-splunk",
                "ocp_namespace": w + "-ocp",
                "jenkins_job_pattern": w + "-jenkins",
                "tags": [w + "-tag"],
                "component_owner_map": {w + "-component": w + "-owner"},
            },
            by=self.admin,
            take=None,
        )
        self.results()
        many([self.tests, self.live, self.releases, self.settings, self.personal])
        return self

    def fill_late(self):
        """What the server's own work takes some time for."""
        self.agents()
        self.run_work()

    def fill_a_little(self):
        """The same tests, suites and builds, and little else."""
        self.o["project"] = self.cast.project(self.lead, self.text("project"))
        self.results()
        self.live()
        return self

    def result(self, name, status="PASSED", suite="suite", **more):
        return {
            "test_name": self.same(name),
            "suite_name": self.same(suite),
            "class_name": self.shared + ".Checks",
            "status": status,
            "duration_ms": 7654,
            **more,
        }

    def results(self):
        """Two builds of the same tests and one report file."""
        p, w = self.o["project"], self.word
        failing = dict(error_message=self.text("error"), stack_trace=self.text("trace") + "\n at " + w + ".java:7")

        def batch(n):
            rows = [
                self.result(
                    f"test {i}", "FAILED" if i < 3 or i == 3 + n else "PASSED", **(failing if i < 4 + n else {})
                )
                for i in range(6)
            ] + [self.result("other", "FAILED", "second suite", **failing)]
            return expect(
                self.lead.batch(
                    p,
                    f"{w}-build-{n}",
                    rows,
                    branch=self.shared + "-branch",
                    commit_hash=("%x" % (10 + n)) * 40,
                    framework="pytest",
                    release_name=self.same("release"),
                    ci_provider="jenkins",
                    ci_repo=f"{w}/repo",
                    pr_number=918273,
                    ci_actor=w + "-actor",
                    jenkins_job=w + "-job",
                    ci_run_url=f"https://ci.example.com/{w}/{n}",
                    environment=self.shared + "-env",
                ),
                202,
            ).json()

        for n in range(2):
            receipt = batch(n)
            if self.lead.settled(receipt) != "succeeded":
                raise SetupFailed("a run was not stored")
            self.o[f"run{n}"], self.o["upload"] = receipt["run_id"], receipt["task_id"]
        for row in expect(self.lead.get(f"runs/{self.o['run1']}/tests", size=200), 200).json()["items"]:
            if row["status"] == "FAILED":
                self.o.setdefault("test", row["id"])
                self.o["test_b"] = row["id"]

    def tests(self):
        p, o, w, me = self.o["project"], self.o, self.word, self.lead.id
        for key in ("suite", "suite_b"):
            self.make(
                key,
                "POST",
                "suites",
                {
                    "project_id": p,
                    "name": self.text("made " + key),
                    "description": self.text("suite text"),
                    "tags": [w + "-tag"],
                    "owner_user_id": me,
                },
            )
        for key in ("case", "case_b", "case_c", "case_d"):
            self.make(
                key,
                "POST",
                "test-management/cases",
                {
                    "project_id": p,
                    "title": self.text(key),
                    "description": self.text("described"),
                    "objective": self.text("objective"),
                    "preconditions": self.text("before"),
                    "steps": [{"step_number": 1, "action": self.text("act"), "expected_result": self.text("see")}],
                    "expected_result": self.text("expected"),
                    "test_data": self.text("data"),
                    "feature_area": self.text("area"),
                    "suite_name": self.suite,
                    "tags": [w + "-tag"],
                    "assignee_id": me,
                },
            )
        case = f"test-management/cases/{o['case']}"
        self.make("comment", "POST", case + "/comments", {"content": self.text("comment")})
        self.make(
            "requirement_link",
            "POST",
            case + "/requirements",
            {"requirement_key": w.upper() + "-7", "requirement_title": self.text("requirement")},
        )
        self.make(
            "case_edited",
            "PATCH",
            case,
            {"expected_version": 1, "title": self.text("case edited"), "change_summary": self.text("changed")},
            take=None,
        )
        self.make("case_in_review", "POST", f"test-management/cases/{o['case_d']}/request-review", {}, take=None)
        self.make(
            "plan",
            "POST",
            "test-management/plans",
            {
                "project_id": p,
                "name": self.text("plan"),
                "description": self.text("plan text"),
                "objective": self.text("aim"),
                "assigned_to_id": me,
                "tags": [w + "-tag"],
            },
        )
        for key, one in (("item", "case"), ("item_b", "case_b")):
            self.make(key, "POST", f"test-management/plans/{o.get('plan')}/items", {"test_case_id": o[one]})
        self.make(
            "item_done",
            "PATCH",
            f"test-management/plans/{o.get('plan')}/items/{o.get('item')}/execute",
            {"execution_status": "failed", "execution_notes": self.text("execution")},
            take=None,
        )
        self.make(
            "strategy",
            "POST",
            "test-management/strategies/ai-generate",
            {"project_id": p, "project_context": self.text("context"), "strategy_name": self.text("strategy")},
        )
        self.make(
            "batch",
            "POST",
            "test-management/cases/ai-generate",
            {"project_id": p, "requirements": self.text("the user can sign in"), "persist": True},
            take="batch_id",
        )
        self.make(
            "ai_task",
            "POST",
            "test-management/cases/ai-requirements/async",
            {"project_id": p, "requirements": self.text("the user can sign out")},
            take="task_id",
        )
        self.make(
            "owner",
            "PUT",
            f"test-management/suite-owners/{self.text('suite')}",
            {"owner_user_id": me},
            take=None,
            project_id=p,
        )
        self.make(
            "suite_review",
            "PUT",
            f"test-management/suite-reviews/by-run/{o['run1']}/{self.text('suite')}",
            {"state": "acknowledged", "note": self.text("suite review")},
        )

    def live(self):
        w, http = self.word, self.lead.http
        for key, ended in (("live", False), ("live_done", True)):
            made = self.make(
                key + "_session",
                "POST",
                "stream/sessions",
                {
                    "project_id": self.o["project"],
                    "client_name": w + "-client",
                    "machine_id": w + "-machine",
                    "build_number": f"{w}-{key}",
                    "framework": "pytest",
                    "branch": self.shared + "-branch",
                    "commit_hash": "c" * 40,
                    "total_tests": 3,
                    "release_name": self.same("release"),
                    "launch_name": self.text("launch"),
                    "suite_name": self.suite,
                    "metadata": {"note": self.text("meta")},
                },
                take="session_id",
            )
            if not made:
                continue
            self.o[key + "_run"] = made["run_id"]
            own = {"session_id": made["session_id"], "run_id": made["run_id"]}
            events = [
                {
                    "event_type": "test_result",
                    "test_name": self.same(f"live {n}"),
                    "suite_name": self.suite,
                    "class_name": self.shared + ".Checks",
                    "status": status,
                    "duration_ms": 7654,
                    "error_message": self.text("live error") if status == "FAILED" else None,
                }
                for n, status in enumerate(("PASSED", "FAILED"))
            ]
            sent = http.post(
                "stream/events/batch",
                json={**own, "events": events},
                headers={"X-Session-Token": made["session_token"]},
            )
            if sent.status_code != 202:
                self.problems[key + "_events"] = f"{sent.status_code} {sent.text[:200]}"
            self.make(
                key + "_http",
                "POST",
                "stream/http-exchanges",
                {
                    **own,
                    "test_name": self.same("live 1"),
                    "class_name": self.shared + ".Checks",
                    "exchanges": [
                        {
                            "method": "GET",
                            "url": f"https://api.example.com/{w}/x",
                            "status_code": 500,
                            "response_body": self.text("body"),
                            "duration_ms": 9,
                        }
                    ],
                },
                take=None,
            )
            if ended:
                self.make(key + "_end", "DELETE", "stream/sessions/" + made["session_id"], take=None)

    def releases(self):
        p, o, w, me = self.o["project"], self.o, self.word, self.lead.id
        for key in ("release", "release_b"):
            self.make(
                key,
                "POST",
                "releases",
                {
                    "project_id": p,
                    "name": self.text(key),
                    "version": w + "-1.0",
                    "description": self.text("release text"),
                    "owner_user_id": me,
                    "planned_date": f"{day_before(-20)}T00:00:00Z",
                    "target_environment": w + "-env",
                    "phases": [
                        {
                            "name": self.text("phase"),
                            "description": self.text("phase text"),
                            "notes": self.text("phase notes"),
                            "planned_start": f"{day_before(-5)}T00:00:00Z",
                            "planned_end": f"{day_before(-9)}T00:00:00Z",
                        }
                    ]
                    if key == "release"
                    else [],
                },
            )
        release = "releases/" + o["release"]
        o["phase"] = expect(self.lead.get(release), 200).json()["phases"][0]["id"]
        self.make("phase_b", "POST", release + "/phases", {"name": self.text("phase b")})
        self.make(
            "linked", "POST", release + "/test-runs", {"test_run_id": o["run1"], "phase_id": o["phase"]}, take=None
        )
        self.make("outcome", "POST", release + "/outcomes", {"outcome": "incident", "reason": self.text("incident")})
        self.make("verdict", "POST", release + "/gate/evaluate", take=None)
        self.make("phase_verdict", "POST", f"{release}/phases/{o['phase']}/gate/evaluate", take=None)
        self.make("active", "POST", release + "/activate", take=None)
        self.make("pack", "POST", release + "/compliance-pack", {"notes": self.text("pack notes")})
        for key, kind, at in (("hold", "release", o["release"]), ("hold_b", "run", o["run0"])):
            self.make(
                key,
                "POST",
                f"projects/{p}/retention-holds",
                {"entity_type": kind, "entity_id": at, "reason": self.text(key)},
            )
        self.make(
            "policy",
            "POST",
            "release-gate-policies",
            {"project_id": p, "name": self.text("gate policy"), "description": self.text("policy text"), "rules": {}},
            by=self.admin,
        )
        self.make("policy_out", "POST", f"release-gate-policies/{o.get('policy')}/publish", by=self.admin, take=None)
        self.make(
            "policy_b",
            "POST",
            "release-gate-policies",
            {"project_id": p, "name": self.text("draft policy"), "rules": {}},
            by=self.admin,
        )
        self.make(
            "rule",
            "POST",
            f"projects/{p}/attribution-rules",
            {
                "name": self.text("attribution"),
                "match_field": "branch",
                "match_pattern": w + "-never",
                "target_release_name": self.text("release"),
            },
        )

    def settings(self):
        p, o, w = "projects/" + self.o["project"], self.o, self.word
        pid = self.o["project"]
        self.make(
            "quota",
            "PUT",
            p + "/llm-quota",
            {"enabled": True, "included_usd": 7654.0, "hard_cap_usd": 9999.0},
            by=self.admin,
            take=None,
        )
        self.make(
            "assumptions", "PUT", p + "/value-metrics/assumptions", {"triage_minutes_per_failure": 76.54}, take=None
        )
        self.make(
            "retention", "PUT", p + "/retention-policy", {"runs_days": 765, "enabled": False}, by=self.admin, take=None
        )
        self.make(
            "transitions",
            "PUT",
            f"notifications/projects/{pid}/transition-policy",
            {"consecutive_failure_threshold": 7},
            take=None,
        )
        self.make(
            "sections",
            "PUT",
            f"notifications/projects/{pid}/email-report-content",
            {"sections": ["project", "run"]},
            take=None,
        )
        self.make(
            "role_sections",
            "PUT",
            f"notifications/projects/{pid}/email-report-roles",
            {"role": "VIEWER", "allowed_sections": ["project"]},
            take=None,
        )
        self.make(
            "github",
            "PUT",
            p + "/github-integration",
            {"repo_owner": w, "repo_name": w + "-repo", "pat": "ghp_" + "Ab1" * 12},
            take=None,
        )
        self.make(
            "gitlab",
            "PUT",
            p + "/integrations/gitlab",
            {"enabled": True, "project_path": f"{w}/repo", "token": "glpat-" + "Ab1" * 7},
            take=None,
        )
        self.make(
            "webhook",
            "POST",
            "webhooks",
            {"name": self.text("hook"), "target_url": f"{NOWHERE}/{w}", "events": ["run.completed"]},
            project_id=pid,
        )
        self.make(
            "ownership",
            "POST",
            p + "/ownership/rules",
            {
                "match_type": "suite_name",
                "match_pattern": self.suite,
                "service_name": w + "-service",
                "team_name": w + "-team",
                "team_contact": w + "-contact",
            },
        )
        self.make(
            "channel",
            "PUT",
            f"{p}/ownership/team-channels/{w}-team",
            {"channel_type": "email", "target": w + "@example.com"},
            take=None,
        )
        self.make(
            "roots",
            "PUT",
            p + "/ownership/source-roots",
            {"roots": [{"prefix": "", "root": f"src/{w}/java"}]},
            take=None,
        )
        self.make(
            "hint",
            "POST",
            p + "/classification-hints",
            {"match_field": "test_name", "pattern": w + " never", "category": "PRODUCT_BUG", "note": self.text("hint")},
        )
        self.make("note", "POST", p + "/timeline-notes", {"starts_on": DAY, "text": self.text("note")})
        self.make(
            "cadence",
            "POST",
            p + "/run-cadences",
            {
                "suite_name": self.suite,
                "mode": "weekly",
                "weekdays": ["mon"],
                "expected_by": "07:54",
                "timezone": "UTC",
            },
        )
        self.make(
            "quarantine",
            "POST",
            "quarantine",
            {
                "project_id": pid,
                "test_fingerprint": mark() + "0001",
                "test_name": self.text("flaky"),
                "suite_name": self.suite,
                "rationale": {"why": self.text("rationale")},
            },
        )
        self.make(
            "quarantine_b",
            "POST",
            "quarantine",
            {"project_id": pid, "test_fingerprint": mark() + "0002", "test_name": self.text("flaky b")},
        )
        self.make(
            "quarantine_ok",
            "POST",
            f"quarantine/{o.get('quarantine_b')}/approve",
            {"notes": self.text("approved")},
            take=None,
        )
        self.make("quarantine_policy", "PUT", p + "/quarantine/policy", {"sla_days": 27}, take=None)
        self.make(
            "deletion",
            "POST",
            p + "/deletion/preview",
            {"suite_names": [self.suite], "suite_match": "any"},
            by=self.admin,
            take="job_id",
        )
        self.make("data_job", "POST", p + "/export")
        self.make(
            "source",
            "POST",
            "knowledge-sources",
            {"source_type": "external_url", "title": self.text("source"), "canonical_url": f"{NOWHERE}/{w}/doc"},
            project_id=pid,
        )

    def personal(self):
        """Things that belong to the lead but tell of the project."""
        p, o, w = self.o["project"], self.o, self.word
        for key, shared, page in (("view", True, "summary_report"), ("view_b", False, "failures")):
            self.make(
                key,
                "POST",
                "saved-views",
                {
                    "project_id": p,
                    "name": self.text(key),
                    "description": self.text("view text"),
                    "page": page,
                    "filters": {"suite_name": self.suite},
                    "is_shared": shared,
                },
            )
        self.make("digest", "POST", "digests/subscriptions", {"project_id": p, "name": self.text("digest")})
        self.make(
            "preference",
            "POST",
            "notifications/preferences",
            {"project_id": p, "channel": "email", "events": ["run_failed"], "email_override": w + "@example.com"},
        )
        self.make(
            "event",
            "POST",
            "onboarding/track",
            {"event_name": w + "_event", "project_id": p, "payload": {"note": self.text("tracked")}},
            take=None,
        )
        self.make("step", "POST", f"onboarding/{p}/skip", {"step_key": "connect_jira"}, take=None)
        made = self.make(
            "key",
            "POST",
            "keys",
            {
                "name": self.text("key"),
                "project_id": p,
                "target_user_id": self.lead.id,
                "expires_days": 1,
                "scopes": ["project:read"],
            },
            by=self.admin,
        )
        if made:
            self.cast.stack.callback(self.admin.send, "DELETE", "keys/" + made["id"])
        made = self.make("share", "POST", f"reports/runs/{o['run1']}/share", {"expiry_days": 1})
        o["share_token"] = made and made["token"]
        self.make(
            "export", "POST", "reports/summary/exports", format="xlsx", background=True, project_id=p, take="export"
        )
        o["export"] = (o.get("export") or {}).get("id")
        self.make("person_export", "POST", "me/data-export")

    def agents(self):
        p, o = self.o["project"], self.o
        agent = self.make(
            "agent",
            "POST",
            "agent-principals",
            {
                "name": self.text("agent"),
                "purpose": self.text("purpose"),
                "sponsor_user_id": self.lead.id,
                "project_ids": [p],
                "permissions": ["analysis.trigger"],
            },
            by=self.admin,
        )
        if agent:
            self.cast.stack.callback(
                self.admin.send, "POST", f"agent-principals/{agent['id']}/revoke", {"reason": "Clean-up"}
            )
        self.make(
            "agent_config",
            "PUT",
            f"projects/{p}/agent-configs/{AGENT}",
            {
                "agent_id": AGENT,
                "timeout_seconds": 59,
                "retry": {"max_attempts": 5, "base_seconds": 30, "cap_seconds": 600},
            },
            take=None,
            headers={"If-Match": "0"},
        )
        made = self.make(
            "workflow",
            "POST",
            f"projects/{p}/workflows/offline/fork",
            {"workflow_id": "wf." + self.word, "name": self.text("workflow"), "description": self.text("flow")},
            take="workflow_id",
        )
        o["workflow_definition"] = (
            {name: made["definition"][name] for name in ("base", "edges", "steps", "workflow_id")} if made else None
        )
        self.make(
            "bulk",
            "POST",
            "agents/pipelines/bulk-trigger",
            {"run_ids": [o["run0"]], "workflow_type": "offline"},
            take="bulk_job_id",
        )
        self.make(
            "invocation",
            "POST",
            f"agents/{AGENT}/invoke",
            {"project_id": p, "input": {"agent_id": AGENT, "payload": {"test_run_id": o["run0"]}}},
        )
        self.make("investigation", "POST", f"runs/{o['run1']}/investigations", take="investigation_id")
        self.make(
            "analysis",
            "POST",
            "analyze",
            {"test_case_id": o["test"], "service_name": self.text("service")},
            take="analysis_id",
        )
        self.make("deep", "POST", "deep-investigate/" + o["run1"], {"mode": "deep"}, take=None)

    def run_work(self):
        """What needs the clusters that the server makes of the failures."""
        p, o = self.o["project"], self.o
        run = "deep-investigate/" + o["run1"]
        found = soon(lambda: self.lead.get(run + "/clusters"), lambda a: a.status_code == 200 and cluster_rows(a), 40)
        rows = cluster_rows(found) if found.status_code == 200 else []
        if not rows:
            self.problems["cluster"] = f"{found.status_code} {found.text[:300]}"
            return
        o["cluster"] = rows[0].get("cluster_id") or rows[0]["id"]
        self.make(
            "defect",
            "POST",
            f"{run}/clusters/{o['cluster']}/promote",
            {
                "title": self.text("promoted"),
                "component": self.text("component"),
                "owner_team": self.word + "-team",
                "description": self.text("defect text"),
            },
            take="defect_id",
        )
        self.make(
            "defect_b",
            "POST",
            "analytics/defects",
            {
                "project_id": p,
                "title": self.text("defect b"),
                "description": self.text("defect text"),
                "severity": "P1",
                "failure_category": "PRODUCT_BUG",
                "component": self.text("component"),
            },
        )
        found = soon(
            lambda: self.lead.get(f"runs/{o['run1']}/decision-reports"), lambda a: a.status_code == 200 and a.json(), 40
        )
        if found.status_code == 200 and found.json():
            report = found.json()[0]
            o["report"], self.report_version = report["report_id"], report["report_version"]
            self.make(
                "chat",
                "POST",
                "chat/sessions",
                {
                    "project_id": p,
                    "title": self.text("chat"),
                    "active_test_run_id": o["run1"],
                    "active_report_id": o["report"],
                    "active_report_version": self.report_version,
                },
            )
        self.make(
            "override",
            "POST",
            f"release-readiness/{o['run1']}/override",
            {"override_recommendation": "GO", "reason": self.text("override reason")},
            take=None,
        )
        self.make("twins", "POST", f"projects/{p}/duplicate-candidates/detect", take=None)
        self.first("candidate", f"projects/{p}/duplicate-candidates")
        o["kept_case"] = o["case"]
        rows = rows_of(expect(self.lead.get("canonical-test-cases", project_id=p, size=200), 200).json())
        for key, name in (("canonical", "test 1"), ("canonical_b", "test 2"), ("canonical_c", "test 0")):
            row = next(row for row in rows if row["test_name"] == self.same(name))
            o[key], self.fingerprint = row["id"], row["test_fingerprint"]
        rows = rows_of(expect(self.lead.get("agents/pipelines", project_id=p, limit=20), 200).json())
        done = [row["id"] for row in rows if row["test_run_id"] == o["run1"]]
        o["pipeline"], o["pipeline_b"] = (done * 2)[:2] if done else (None, None)
        self.first("event", f"projects/{p}/activity", limit=5)
        self.first("review", f"projects/{p}/reviews")
        self.first("version", f"runs/{o['run1']}/ai-history", "version_id")
        self.first("sign_in", "auth/sessions")

    def first(self, key, path, field="id", **params):
        """The ID of the first row of a list, which the server may still be making."""
        answer = soon(lambda: self.lead.get(path, **params), lambda a: a.status_code != 200 or rows_of(a.json()), 15)
        rows = rows_of(answer.json()) if answer.status_code == 200 else []
        if rows:
            self.o[key] = rows[0][field]
        else:
            self.problems[key] = f"GET {path} {answer.status_code} holds no row"


def cluster_rows(answer):
    return rows_of(answer.json())


def rows_of(body):
    """The rows of a list answer, in whichever field it keeps them."""
    if isinstance(body, list):
        return body
    for name in ("items", "clusters", "versions", "sessions", "rows"):
        if isinstance(body.get(name), list):
            return body[name]
    return []


#: Path parameters: (name, a part of the path or "", the object that fills it). The first that fits counts.
IN_PATH = (
    ("run_id", "/releases/{release_id}/test-runs/", "run1"),
    ("run_id", "/agents/active-runs/", "live_run"),
    ("run_id", "/ws/events/", "live_run"),
    ("run_id", "", "run1"),
    ("test_run_id", "", "run1"),
    ("project_id", "", "project"),
    ("release_id", "", "release"),
    ("phase_id", "", "phase"),
    ("agent_id", "/agent-principals/", "agent"),
    ("agent_id", "", "agent_kind"),
    ("workflow_id", "", "workflow"),
    ("base", "", "base"),
    ("case_id", "", "case"),
    ("test_case_id", "", "test"),
    ("test_id", "", "test"),
    ("analysis_id", "", "analysis"),
    ("canonical_id", "", "canonical"),
    ("cluster_id", "", "cluster"),
    ("defect_id", "", "defect"),
    ("suite_id", "", "suite"),
    ("suite_name", "", "suite_name"),
    ("team_name", "", "team"),
    ("plan_id", "", "plan"),
    ("item_id", "", "item"),
    ("strategy_id", "", "strategy"),
    ("requirement_link_id", "", "requirement_link"),
    ("task_id", "/ai-task/", "ai_task"),
    ("task_id", "", "upload"),
    ("rule_id", "/ownership/", "ownership"),
    ("rule_id", "", "rule"),
    ("hint_id", "", "hint"),
    ("note_id", "", "note"),
    ("cadence_id", "", "cadence"),
    ("candidate_id", "", "candidate"),
    ("action_id", "", "action"),
    ("hold_id", "/identity/", None),
    ("hold_id", "", "hold"),
    ("job_id", "", "deletion"),
    ("data_job_id", "", "data_job"),
    ("export_id", "", "export"),
    ("bulk_job_id", "", "bulk"),
    ("pipeline_id", "", "pipeline"),
    ("invocation_id", "", "invocation"),
    ("investigation_id", "", "investigation"),
    ("report_id", "", "report"),
    ("review_id", "", "review"),
    ("version_id", "", "version"),
    ("request_id", "/quarantine/", "quarantine"),
    ("pack_id", "", "pack"),
    ("policy_id", "", "policy"),
    ("subscription_id", "", "webhook"),
    ("sub_id", "", "digest"),
    ("view_id", "", "view_b"),
    ("pref_id", "", "preference"),
    ("session_id", "/chat/", "chat"),
    ("session_id", "", "live_session"),
    ("source_id", "", "source"),
    ("key_id", "", "key"),
    ("link_id", "", "share"),
    ("token", "", "share_token"),
    ("sign_in_id", "", "sign_in"),
    ("subject_job_id", "", "person_export"),
    ("event_id", "/activity/", "event"),
    ("entity_type", "", "entity_type"),
    ("entity_id", "", "release"),
    ("user_id", "/scim/", None),
    ("user_id", "", "lead"),
    ("provider", "", "provider"),
    ("lang", "", "lang"),
    ("flag_key", "", "flag"),
    ("key", "", "flag"),
    ("resource_type", "", "resource_type"),
    ("filename", "", None),
)
FIXED = {
    "agent_kind": AGENT,
    "base": "offline",
    "entity_type": "release",
    "provider": "github",
    "lang": "python",
    "flag": "agent_principals",
    "resource_type": "User",
}
#: Query parameters that name something of a project.
IN_QUERY = {
    "project_id": "project",
    "active_project_id": "project",
    "release_id": "release",
    "suite_name": "suite_name",
    "suite": "suite_name",
    "run_id": "run1",
    "test_run_id": "run1",
    "left": "run0",
    "right": "run1",
    "a": "pipeline",
    "b": "pipeline_b",
    "fingerprint": "fingerprint",
    "test_fingerprint": "fingerprint",
    "cluster_id": "cluster",
    "q": "shared",
    "search": "shared",
    "pattern": "shared",
    "baseline_run_id": "run0",
    "saved_view_id": "view",
    "actor_id": "lead",
    "sponsor_user_id": "lead",
    "user_id": "lead",
    "suite_id": "suite",
    "entity_id": "release",
    "history_release_id": "release",
    "record": "no",
    "kind": "kind",
    "match_field": "match_field",
    "from": "from",
    "to": "to",
    "commit": "commit",
    "environment": "environment",
    "max_age_hours": "hours",
    "corpus_version": "corpus",
    "pipeline_run_id": "pipeline",
    "test_case_id": "test",
}


def value_of(filled, name):
    if name in FIXED:
        return FIXED[name]
    given = {
        "lead": filled.lead.id,
        "member": getattr(filled, "member", None),
        "suite_name": filled.suite,
        "team": filled.word + "-team",
        "fingerprint": filled.fingerprint,
        "shared": filled.shared,
        "no": "false",
        "match_field": "test_name",
        "from": day_before(310),
        "to": day_before(-2),
        "commit": "b" * 40,
        "environment": filled.shared + "-env",
        "hours": 24,
        "corpus": "v1",
    }
    return given.get(name, filled.o.get(name))


def path_for(route, filled, places=None):
    """The path with the IDs of a project's objects, or the name of what is missing."""
    path = route["path"]
    for name in re.findall(r"\{(\w+)\}", route["path"]):
        source = (places or {}).get(name) or next(
            (source for wanted, part, source in IN_PATH if wanted == name and part in route["path"]), None
        )
        value = value_of(filled, source) if source else None
        if value is None:
            raise LookupError(name)
        path = path.replace("{%s}" % name, quote(str(value), safe=""))
    return path


def names_in_query(route):
    return {p["name"]: p.get("required", False) for p in route["params"] if p["in"] == "query"}


class Steady(Cast):
    """A cast whose connections are given up before the server closes them for standing idle."""

    def client(self):
        return self.stack.enter_context(
            httpx.Client(base_url=SERVER + "/api/v1/", timeout=60, trust_env=False, transport=Wire())
        )


JOB_ROLES = ("RELEASE_MANAGER", "PROJECT_MANAGER", "PRODUCT_MANAGER", "DEVELOPER")
SCOPES = ("project:read", "project:write", "project:admin", "stream:write")


class World:
    """Project A holds everything. Project B holds the same tests under the same names. And people and keys around them."""

    def __init__(self, cast, unhurried=False):
        self.cast, self.admin, self.unhurried = cast, cast.admin, unhurried
        self.switch_on_knowledge()
        single = ("VIEWER", "TESTER", "QA_ENGINEER")
        made = many(
            [
                lambda who=who: cast.person(*who)
                for who in (
                    ("QA_LEAD",),
                    ("QA_LEAD",),
                    ("QA_LEAD", JOB_ROLES),
                    ("VIEWER",),
                    ("TESTER",),
                    ("QA_ENGINEER",),
                    ("DEVELOPER", JOB_ROLES[:3]),
                    ("QA_LEAD",),
                    ("VIEWER",),
                    *((role,) for role in single),
                    ("DEVELOPER", JOB_ROLES[:3]),
                )
            ]
        )
        (
            self.lead,
            self.other_lead,
            self.stranger,
            self.viewer,
            self.tester,
            self.engineer,
            self.jobs,
            self.reader,
            self.local,
        ) = made[:9]
        self.others = {**dict(zip((*single, "JOBS"), made[9:])), "QA_LEAD": self.other_lead}
        shared = "cm" + mark()[:8]
        self.a = Filled(cast, self.lead, "va" + mark()[:8], shared)
        self.b = Filled(cast, self.other_lead, "vb" + mark()[:8], shared)
        many([self.a.fill, self.b.fill_a_little])
        a, b = self.a.o["project"], self.b.o["project"]
        many(
            [
                lambda who=who, role=role, extra=extra: cast.join(a, who, role, extra)
                for who, role, extra in (
                    (self.viewer, "VIEWER", ()),
                    (self.tester, "TESTER", ()),
                    (self.engineer, "QA_ENGINEER", ()),
                    (self.jobs, "DEVELOPER", JOB_ROLES[:3]),
                    (self.reader, "VIEWER", ()),
                    (self.local, "ADMIN", ()),
                )
            ]
            + [lambda who=who: cast.join(b, who) for who in (self.lead, *made[9:])]
        )
        self.key_b, self.key_a = self.key(self.lead, b, SCOPES), self.key(self.lead, a, SCOPES[:1])
        self.root_key_b, self.root_key_a = self.key(self.admin, b, SCOPES), self.key(self.admin, a, SCOPES[:1])
        self.agent_b = self.agent_key(b)
        self.late = ThreadPoolExecutor(1)
        cast.stack.callback(self.late.shutdown)
        self.later = self.late.submit(self.a.fill_late)
        self.a.newcomer, self.a.member, self.a.engineer = self.others["VIEWER"].id, self.jobs.id, self.engineer.id
        self.a.other_project = b
        self.readers = {
            "outsider": self.stranger.http,
            "key of B": self.key_b,
            "agent key of B": self.agent_b,
            "lead of A": self.lead.http,
            **{"member of B " + role: person.http for role, person in self.others.items()},
        }
        self.writers = {
            "viewer": self.viewer.http,
            "tester": self.tester.http,
            "QA engineer": self.engineer.http,
            "QA lead": self.lead.http,
            "job roles": self.jobs.http,
            "QA lead who is a viewer here": self.reader.http,
            "viewer who is administrator here": self.local.http,
            "outsider": self.stranger.http,
            "key of B": self.root_key_b,
            "read-only key": self.root_key_a,
            "own key of B": self.key_b,
            "own read-only key": self.key_a,
        }
        self.tag, self.marks, self.before = mark()[:6], [], None

    def next_mark(self, *what):
        """A text of its own for one call, by which its traces are known."""
        self.marks.append(what)
        return f"zq{self.tag}n{len(self.marks) - 1}q"

    def settled(self):
        """Wait for the server's own work on project A, once."""
        self.later.result()
        self.secrets = {
            value: name for name, value in self.a.o.items() if isinstance(value, str) and UUID.fullmatch(value)
        }
        return self

    def role_for(self, route):
        """One of the ordinary roles for each route, always the same one."""
        roles = sorted(self.others)
        return roles[zlib.crc32(route["path"].encode()) % len(roles)]

    def switch_on_knowledge(self):
        """Knowledge sources are switched on for the whole instance, and off again if they were."""
        before = expect(self.admin.get("feature-flags/knowledge_rag"), 200).json()["enabled_global"]
        if not before:
            expect(self.admin.send("PATCH", "feature-flags/knowledge_rag", {"enabled_global": True}), 200)
            self.cast.stack.callback(self.admin.send, "PATCH", "feature-flags/knowledge_rag", {"enabled_global": False})

    def holder(self, issued):
        self.cast.stack.callback(self.admin.send, "DELETE", "keys/" + issued["id"])
        http = self.cast.client()
        http.headers["X-API-Key"] = issued["raw_key"]
        return http

    def key(self, owner, project, scopes):
        return self.holder(
            expect(
                self.admin.send(
                    "POST",
                    "keys",
                    {
                        "name": "sweep-" + mark(),
                        "project_id": project,
                        "target_user_id": owner.id,
                        "expires_days": 1,
                        "scopes": list(scopes),
                    },
                ),
                201,
            ).json()
        )

    def agent_key(self, project):
        """An agent for both projects, sponsored by a member of both, with a key of one."""
        agent = expect(
            self.admin.send(
                "POST",
                "agent-principals",
                {
                    "name": "sweep-" + mark(),
                    "purpose": "Synthetic check",
                    "sponsor_user_id": self.lead.id,
                    "project_ids": [self.a.o["project"], project],
                    "permissions": ["run.ingest", "analysis.trigger", "classification.correct"],
                },
            ),
            201,
        ).json()["id"]
        self.cast.stack.callback(self.admin.send, "POST", f"agent-principals/{agent}/revoke", {"reason": "Clean-up"})
        return self.holder(
            expect(
                self.admin.send(
                    "POST",
                    f"agent-principals/{agent}/keys",
                    {"project_id": project, "scopes": ["project:read", "project:write", "stream:write"]},
                ),
                201,
            ).json()
        )


def schema_of(route):
    """The JSON schema of a route's body, or an empty one."""
    for content in route["body"].values():
        found = content.get("schema", content)
        for _ in range(5):
            if "anyOf" in found:
                found = next((one for one in found["anyOf"] if one.get("type") != "null"), {})
            if "$ref" not in found:
                return found
            found = SCHEMAS.get(found["$ref"].rsplit("/", 1)[-1], {})
    return {}
