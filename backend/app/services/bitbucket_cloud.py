"""Bitbucket Cloud 2.0 protocol. Workspace identities and page numbers are Cloud-specific."""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from app.services.bitbucket_source import (
    Details,
    INVALID,
    PAGE,
    Paths,
    Read,
    Source,
    repository,
)
from app.services.change_source import (
    Change,
    ChangeUnavailable,
    LIST_LIMIT,
    UpdatedPull,
)
from app.services.redaction_service import redact_text


def _time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ChangeUnavailable(INVALID)
    return stamp.astimezone(UTC)


def _repo(side: dict[str, Any]) -> str:
    return repository(side["repository"]["full_name"])


def _page(data: dict[str, Any], page: int, limit: int) -> tuple[list, bool]:
    rows = data["values"]
    if (
        not isinstance(rows, list)
        or len(rows) > limit
        or data.get("page", page) != page
        or (data.get("next") and len(rows) != limit)
    ):
        raise ChangeUnavailable(INVALID)
    # Never follow the response URL, even for a continuation.
    return rows, bool(data.get("next"))


class Cloud(Source):
    def details(self, raw: dict[str, Any]) -> Details:
        src, dest = raw["source"], raw["destination"]
        if self.target.provider != "bitbucket_cloud" or _repo(dest) != self.target.repo:
            raise ChangeUnavailable(INVALID)
        state = raw["state"]
        draft = raw.get("draft", False)
        if (
            state not in {"OPEN", "MERGED", "DECLINED", "SUPERSEDED"}
            or type(draft) is not bool
        ):
            raise ChangeUnavailable(INVALID)
        user = raw.get("author") or {}
        number = raw["id"]
        stamp = _time(raw["updated_on"])
        change = Change(
            provider="bitbucket_cloud",
            repository=self.target.repo,
            number=number,
            head_sha=src["commit"]["hash"],
            base_sha=dest["commit"]["hash"],
            merge_sha=(raw.get("merge_commit") or {}).get("hash")
            if state == "MERGED"
            else None,
            base_branch=dest["branch"]["name"],
            title=redact_text(raw["title"])[:512],
            author_login=redact_text(user["nickname"])[:255]
            if user.get("nickname")
            else None,
            account_type="user" if user.get("type") == "user" else "unknown",
            url=self.target.link(number),
            is_fork=_repo(src) != self.target.repo,
            state=(
                "merged"
                if state == "MERGED"
                else "closed"
                if state != "OPEN"
                else "draft"
                if draft
                else "open"
            ),
            closed_at=stamp if state != "OPEN" else None,
        )
        return Details(
            change,
            src["branch"]["name"],
            redact_text(raw.get("description") or "")[:16384],
            stamp,
        )

    async def paths(self, io: Read, change: Change) -> tuple[list[Paths], int]:
        # Use a pinned comparison on the configured repository. The PR
        # diffstat shortcut may redirect and is deliberately not used.
        root = f"{self.target.root}/diffstat/{change.head_sha}..{change.base_sha}"
        pairs = []
        total = None
        for page in range(1, LIST_LIMIT // PAGE + 1):
            data = await io.json(f"{root}?page={page}&pagelen={PAGE}")
            rows, more = _page(data, page, PAGE)
            if page == 1:
                total = data.get("size")
                if total is not None and (
                    type(total) is not int or total < 0 or total > 2**31 - 1
                ):
                    raise ChangeUnavailable(INVALID)
            elif total != data.get("size"):
                raise ChangeUnavailable(INVALID)
            for row in rows:
                kind = row["status"]
                if kind not in {"added", "removed", "modified", "renamed", "copied"}:
                    raise ChangeUnavailable(INVALID)
                pairs.append(
                    Paths(
                        None if kind == "added" else row["old"]["path"],
                        None if kind == "removed" else row["new"]["path"],
                    )
                )
            if not more:
                if total is not None and total != len(pairs):
                    raise ChangeUnavailable(INVALID)
                return pairs, 0
        if total is None or total <= len(pairs):
            raise ChangeUnavailable(
                "Bitbucket could not confirm the complete file list."
            )
        return pairs, total - len(pairs)

    def raw(self, encoded: str, commit: str) -> str:
        return f"{self.target.root}/src/{commit}/{encoded}"

    async def updates(
        self, repository: str, page: int, since: datetime | None
    ) -> tuple[list[UpdatedPull], bool]:
        if type(page) is not int or page < 1:
            raise ChangeUnavailable(INVALID)
        states = ["OPEN", "MERGED", "DECLINED", "SUPERSEDED"] if since else ["OPEN"]
        query = urlencode(
            {"page": page, "pagelen": 50, "state": states, "sort": "-updated_on"},
            doseq=True,
        )
        async with self.session(repository) as io:
            values, more = _page(
                await io.json(f"{self.target.pulls}?{query}"), page, 50
            )
            result: list[UpdatedPull] = []
            for raw in values:
                info = self.details(raw)
                if since and info.updated < since:
                    return result, False
                result.append(
                    UpdatedPull(
                        info.change.number,
                        info.updated,
                        info.change.head_sha,
                        info.change.state,
                    )
                )
            return result, more
