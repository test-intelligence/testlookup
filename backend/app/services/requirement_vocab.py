"""Requirement records and the coverage matrix: their words, limits and sentences (TM-7). Pure: no session, no I/O.

The key itself, its normaliser and the link types are older and stay in
``core/test_library_vocab``.
"""
from __future__ import annotations

ACTIVE, RETIRED = "active", "retired"
STATUSES: tuple[str, ...] = (ACTIVE, RETIRED)

MANUAL, FROM_CASE, FROM_BATCH, FROM_KNOWLEDGE = "manual", "test_case", "generation_batch", "knowledge_source"
#: Where a record came from. ``test_case``: a test case links the key and nobody has changed the record since.
SOURCES: tuple[str, ...] = (MANUAL, FROM_CASE, FROM_BATCH, FROM_KNOWLEDGE)

DESCRIPTION_MAX = 20_000
URL_MAX = 1000

# ── the matrix ───────────────────────────────────────────────────────────────

VERIFIED, PARTLY, FAILED, BLOCKED, NOT_RUN, NOT_COVERED = (
    "verified", "partly_verified", "failed", "blocked", "not_run", "not_covered",
)
#: What the results say about a requirement, the one that needs attention first.
RESULT_STATES: tuple[str, ...] = (FAILED, BLOCKED, NOT_COVERED, NOT_RUN, PARTLY, VERIFIED)
#: What the links alone say: the gap reasons, or ``verified``.
LINK_STATES: tuple[str, ...] = ("no_link", "related_only", "partly_verified", "verified")
#: The results of a test plan run that say something about a requirement: a skipped case does not.
COUNTED_RESULTS: tuple[str, ...] = ("failed", "blocked", "passed")

PAGE_SIZE_MAX = 100
#: The most test cases one requirement lists in the matrix. Its totals count all of them.
CASES_PER_REQUIREMENT = 50

# ── the look-up in the project's tracker (R3) ────────────────────────────────

JIRA, GITHUB, GITLAB = "jira", "github", "gitlab"
TRACKERS: tuple[str, ...] = (JIRA, GITHUB, GITLAB)
TRACKER_NAMES = {JIRA: "Jira", GITHUB: "GitHub", GITLAB: "GitLab"}
#: The most issues one run asks for, the pause between two of them, and how long one run may take.
LOOKUPS_PER_RUN = 200
LOOKUP_PAUSE_SECONDS = 0.2
LOOKUP_MAX_SECONDS = 300
#: An answer is asked for again after this long.
LOOKUP_REFRESH_HOURS = 24
LOOKUP_LOCK_TTL_SECONDS = 900

LOOKUP_OFF = "Choose where to look up requirements first."
TRACKER_INVALID = "tracker must be jira, github, gitlab or null."
OFFLINE = "Offline mode is on, so nothing outside this server is contacted."
JIRA_OFF = "Jira is not connected. An administrator connects it under Admin → Integrations → Integrations."
JIRA_NO_KEY = "This project has no Jira project key. Set it in the project's settings first."
GITHUB_OFF = "This project has no GitHub connection that is switched on."
GITLAB_OFF = "This project has no GitLab connection that is switched on."
NO_TOKEN = "The {name} connection of this project has no token that works."
HOST_REFUSED = "The address of {name} is not one this server may contact."
NO_ISSUE = "{name} has no issue {issue}, or the connection cannot read it."
PULL_REQUEST = "{issue} is a pull request in GitHub, not an issue."
SLOW_DOWN = "{name} asked for fewer requests. The rest is looked up later."
SIGN_IN_REFUSED = "{name} refused the connection's sign-in (HTTP {status})."
NOT_ANSWERED = "{name} did not answer ({what}). The rest is looked up later."

# ── sentences ────────────────────────────────────────────────────────────────

NOT_FOUND = "Requirement not found"
EXISTS = "{key} is already a requirement of this project."
RETIRED_KEY = "{key} is retired. Restore the requirement to link test cases to it."
STILL_LINKED = "{count} link {key}. Retire it instead, or remove the links first."
STATUS_INVALID = "status must be active or retired."
URL_INVALID = "The link must be a web address that starts with http:// or https://, at most 1,000 characters."
NOTHING_TO_CHANGE = "Send a title, a description, a link or a status."
LINK_STATE_INVALID = "coverage must be verified, partly_verified, related_only or no_link."
RESULT_STATE_INVALID = "result must be failed, blocked, not_covered, not_run, partly_verified or verified."
RELEASE_NOT_FOUND = "That release is not in this project."
BASELINE_NOT_FOUND = "That baseline is not in this project."
RUNS_OFF = "Test plan runs are off for this project, so only the links are counted."


def cases_text(count: int) -> str:
    return "1 test case" if count == 1 else f"{count:,} test cases"
