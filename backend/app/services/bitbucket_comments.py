"""List every visible top-level comment before creating one project summary."""

from dataclasses import dataclass
from typing import Any

from app.services import bitbucket_cloud, bitbucket_dc
from app.services.bitbucket_source import PAGE, Read


@dataclass(frozen=True)
class Match:
    id: int
    body: str
    version: int | None


async def lookup(io: Read, number: int, marker: str) -> Match | None:
    cloud = io.target.provider == "bitbucket_cloud"
    root = f"{io.target.pulls}/{number}"
    author = io.target.comment_author
    if not author:
        raise ValueError("Missing service user")
    found = None
    start = 0
    for page in range(1, 6):
        if cloud:
            data = await io.json(f"{root}/comments?pagelen={PAGE}&page={page}")
            rows, more = bitbucket_cloud._page(data, page, PAGE)
            candidates = [row for row in rows if not row.get("deleted")]
        else:
            data = await io.json(f"{root}/activities?limit={PAGE}&start={start}")
            rows, offset = bitbucket_dc._page(data, start, PAGE)
            more = offset is not None
            start = offset or 0
            candidates = [
                row["comment"]
                for row in rows
                if "comment" in row or row.get("action") == "COMMENTED"
            ]
        for row in candidates:
            body = row["content"]["raw"] if cloud else row["text"]
            if not body.startswith(marker):
                continue
            identifier = row["id"]
            owner = row["user"]["uuid"] if cloud else row["author"]["id"]
            version = None if cloud else row["version"]
            if (
                found
                or type(identifier) is not int
                or identifier < 1
                or str(owner) != author
                or (
                    not cloud
                    and (
                        type(owner) is not int
                        or type(version) is not int
                        or version < 0
                    )
                )
                or row.get("parent")
                or row.get("inline")
                or row.get("anchor")
            ):
                raise ValueError("Cannot confirm unique summary ownership")
            found = Match(identifier, body, version)
        if not more:
            return found
    raise ValueError("Incomplete comment listing")


async def write(io: Read, number: int, existing: Match | None, body: str) -> str:
    url = f"{io.target.pulls}/{number}/comments"
    payload: dict[str, Any] = {"text": body}
    if io.target.provider == "bitbucket_cloud":
        payload = {"content": {"raw": body}}
    elif existing:
        payload["version"] = existing.version
    async with io.client.stream(
        "PUT" if existing else "POST",
        f"{url}/{existing.id}" if existing else url,
        follow_redirects=False,
        json=payload,
    ) as response:
        if response.status_code not in (200, 201):
            raise RuntimeError("Bitbucket did not accept the comment")
    return "updated" if existing else "created"
