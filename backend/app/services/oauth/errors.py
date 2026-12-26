"""The two ways an OAuth request is refused."""
from __future__ import annotations


class OAuthError(Exception):
    """An error in the words of RFC 6749: answered as JSON, or sent back to the client in the redirect."""

    def __init__(self, error: str, description: str, *, status_code: int = 400) -> None:
        super().__init__(f"{error}: {description}")
        self.error = error
        self.description = description
        self.status_code = status_code


class PageRefusal(Exception):
    """A refusal shown to the person on the page, because no redirect address can be trusted yet."""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status_code = status_code
