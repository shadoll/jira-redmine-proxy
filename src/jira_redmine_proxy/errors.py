"""Error type that renders as a Jira-style error body."""

from __future__ import annotations


class ProxyError(Exception):
    def __init__(self, status: int, message: str, errors: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.errors = errors or {}

    def body(self) -> dict:
        return {"errorMessages": [self.message], "errors": self.errors}


class UnsupportedJql(ProxyError):
    def __init__(self, message: str):
        super().__init__(400, f"Error in the JQL query: {message}", {"jql": message})
