"""Bitbucket Data Center project/repository REST 1.0 read protocol."""

from datetime import UTC, datetime
from typing import Any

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


def _time(value: int) -> datetime:
    if type(value) is not int or value <= 0:
        raise ChangeUnavailable(INVALID)
    return datetime.fromtimestamp(value / 1000, UTC)


def _repo(ref: dict[str, Any]) -> str:
    item = ref["repository"]
    return repository(item["project"]["key"] + "/" + item["slug"])


def _page(data: dict[str, Any], start: int, limit: int) -> tuple[list, int | None]:
    values = data["values"]
    if (
        not isinstance(values, list)
        or len(values) > limit
        or data["start"] != start
        or data["size"] != len(values)
        or type(data["isLastPage"]) is not bool
    ):
        raise ChangeUnavailable(INVALID)
    if data["isLastPage"]:
        return values, None
    offset = data["nextPageStart"]
    if type(offset) is not int or offset <= start or not values:
        raise ChangeUnavailable(INVALID)
    return values, offset


class DataCenter(Source):
    def details(self, raw: dict[str, Any]) -> Details:
        src, dest = raw["fromRef"], raw["toRef"]
        if self.target.provider != "bitbucket_dc" or _repo(dest) != self.target.repo:
            raise ChangeUnavailable(INVALID)
        state = raw["state"]
        if (
            state not in {"OPEN", "MERGED", "DECLINED"}
            or type(raw["version"]) is not int
        ):
            raise ChangeUnavailable(INVALID)
        draft = raw.get("draft", False)
        if type(draft) is not bool:
            raise ChangeUnavailable(INVALID)
        user = raw["author"]["user"]
        merge = (raw.get("properties") or {}).get("mergeCommit") or {}
        number = raw["id"]
        change = Change(
            provider="bitbucket_dc",
            repository=self.target.repo,
            number=number,
            head_sha=src["latestCommit"],
            base_sha=dest["latestCommit"],
            merge_sha=merge.get("id") if state == "MERGED" else None,
            base_branch=dest["displayId"],
            title=redact_text(raw["title"])[:512],
            author_login=redact_text(user["name"])[:255] if user.get("name") else None,
            account_type="user" if user.get("type") == "NORMAL" else "unknown",
            url=self.target.link(number),
            is_fork=_repo(src) != self.target.repo,
            state=(
                "merged"
                if state == "MERGED"
                else "closed"
                if state == "DECLINED"
                else "draft"
                if draft
                else "open"
            ),
            closed_at=_time(raw["closedDate"]) if state != "OPEN" else None,
        )
        return Details(
            change,
            src["displayId"],
            redact_text(raw.get("description") or "")[:16384],
            _time(raw["updatedDate"]),
            raw["version"],
        )

    async def paths(self, io: Read, change: Change) -> tuple[list[Paths], int]:
        start = 0
        pairs = []
        for _ in range(LIST_LIMIT // PAGE):
            url = f"{self.target.pulls}/{change.number}/changes?start={start}&limit={PAGE}"
            values, offset = _page(await io.json(url), start, PAGE)
            for row in values:
                kind = row["type"]
                if kind not in {"ADD", "DELETE", "MODIFY", "MOVE", "COPY"}:
                    raise ChangeUnavailable(INVALID)
                name = row["path"]["toString"]
                old = row["srcPath"]["toString"] if kind in {"MOVE", "COPY"} else name
                pairs.append(
                    Paths(
                        None if kind == "ADD" else old,
                        None if kind == "DELETE" else name,
                    )
                )
            if offset is None:
                return pairs, 0
            start = offset
        raise ChangeUnavailable("Bitbucket could not confirm the complete file list.")

    def raw(self, encoded: str, commit: str) -> str:
        return f"{self.target.root}/raw/{encoded}?at={commit}"

    async def updates(
        self, repository: str, page: int, since: datetime | None
    ) -> tuple[list[UpdatedPull], bool]:
        if type(page) is not int or page < 1:
            raise ChangeUnavailable(INVALID)
        # The poll queue persists a page number. Refuse non-contiguous
        # offsets so a site-specific cap cannot silently skip an interval.
        limit = 25
        start = (page - 1) * limit
        state = "ALL" if since else "OPEN"
        async with self.session(repository) as io:
            data = await io.json(
                f"{self.target.pulls}?state={state}&order=NEWEST&start={start}&limit={limit}"
            )
            values, offset = _page(data, start, limit)
            if offset is not None and offset != start + limit:
                raise ChangeUnavailable(INVALID)
            result = []
            for raw in values:
                info = self.details(raw)
                if not since or info.updated >= since:
                    result.append(
                        UpdatedPull(
                            info.change.number,
                            info.updated,
                            info.change.head_sha,
                            info.change.state,
                        )
                    )
            return result, offset is not None
