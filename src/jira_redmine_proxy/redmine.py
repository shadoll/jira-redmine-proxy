"""Redmine REST client. One RedmineSession for each incoming request."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .cache import TtlCache, make_owner
from .config import Settings
from .errors import ProxyError
from .target import Resolver, check_host

log = logging.getLogger("jira_redmine_proxy")


class RedmineSession:
    def __init__(self, http: httpx.AsyncClient, settings: Settings, resolver: Resolver, base_url: str, api_key: str,
                 cache: TtlCache | None = None):
        self._http = http
        self._settings = settings
        self._resolver = resolver
        self.base_url = base_url
        self._api_key = api_key
        self._cache: dict[str, Any] = {}  # memo for this request only
        self._shared = cache or TtlCache(enabled=False)
        self._owner = make_owner(base_url, api_key)  # (host, SHA-256 of the key): the raw key is not a cache key

    async def request(self, method: str, path: str, params: Any = None, json: Any = None) -> Any:
        if method.upper() == "GET":
            return await self._send(method, path, params, json)
        try:
            return await self._send(method, path, params, json)
        finally:
            self._shared.invalidate(self._owner)  # any write clears the cache of this user

    async def _send(self, method: str, path: str, params: Any = None, json: Any = None) -> Any:
        url = self.base_url + path
        origin = urlsplit(url)
        for _ in range(self._settings.max_redirects + 1):
            try:
                response = await self._http.request(
                    method, url, params=params, json=json,
                    headers={"X-Redmine-API-Key": self._api_key, "Accept": "application/json"},
                    timeout=self._settings.timeout, follow_redirects=False,
                )
            except httpx.HTTPError:
                raise ProxyError(502, "Cannot reach the Redmine server.") from None
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location", "")
                target = urlsplit(urljoin(url, location))
                same_host = (target.hostname or "").lower() == (origin.hostname or "").lower()
                same_scheme = target.scheme == origin.scheme and target.port == origin.port
                https_upgrade = origin.scheme == "http" and target.scheme == "https"
                if not same_host or not (same_scheme or https_upgrade):
                    raise ProxyError(502, "Redmine sent a redirect to another host. The proxy refuses it.")
                url = target.geturl()
                await check_host(f"{target.scheme}://{target.netloc}", self._settings, self._resolver)
                params = None if "?" in url else params
                continue
            return self._finish(response)
        raise ProxyError(502, "Redmine sent too many redirects.")

    @staticmethod
    def _finish(response: httpx.Response) -> Any:
        code = response.status_code
        if code in (200, 201):
            try:
                return response.json()
            except ValueError:
                raise ProxyError(502, "Redmine sent a response that is not JSON. Check the Redmine URL.") from None
        if code in (204, 205):
            return None
        if code == 401:
            raise ProxyError(401, "Redmine rejected the API key.")
        if code == 403:
            raise ProxyError(403, "Redmine denied access for this API key.")
        if code == 404:
            raise ProxyError(404, "The resource does not exist in Redmine, or the API key cannot see it.")
        if code == 422:
            try:
                messages = [str(m) for m in response.json().get("errors", [])]
            except (ValueError, AttributeError):
                messages = []
            raise ProxyError(400, "; ".join(messages) or "Redmine refused the change.")
        raise ProxyError(502, f"Redmine returned the unexpected status {code}.")

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params=params or None)

    async def get_all(self, path: str, key: str, limit: int = 100, max_items: int = 2000, **params: Any) -> list[dict]:
        items: list[dict] = []
        while len(items) < max_items:
            page = await self.get(path, limit=limit, offset=len(items), **params)
            chunk = page.get(key, [])
            items.extend(chunk)
            if not chunk or len(items) >= page.get("total_count", 0):
                break
        return items

    # Cached lookups. Memo for this request first, then the shared TTL cache.
    async def _cached(self, name: str, loader, group: str = "lookups"):
        if name not in self._cache:
            self._cache[name] = await self._shared.get_or_load(group, self._owner, name, loader)
        return self._cache[name]

    async def me(self) -> dict:
        async def load():
            return (await self.get("/users/current.json"))["user"]
        return await self._cached("me", load, "users")

    async def statuses(self) -> list[dict]:
        async def load():
            return (await self.get("/issue_statuses.json")).get("issue_statuses", [])
        return await self._cached("statuses", load)

    async def projects(self) -> list[dict]:
        return await self._cached("projects", lambda: self.get_all("/projects.json", "projects"))

    async def priorities(self) -> list[dict]:
        async def load():
            return (await self.get("/enumerations/issue_priorities.json")).get("issue_priorities", [])
        return await self._cached("priorities", load)

    async def trackers(self) -> list[dict]:
        async def load():
            return (await self.get("/trackers.json")).get("trackers", [])
        return await self._cached("trackers", load)

    async def members(self, project_id: int) -> list[dict]:
        """Memberships of one project (for assignable users and user search)."""
        return await self._cached(f"members:{project_id}",
                                  lambda: self.get_all(f"/projects/{project_id}/memberships.json", "memberships"), "users")

    async def versions_of(self, project_id: int) -> list[dict]:
        """Versions of one project. A project that hides its versions (403 or 404) gives an empty list."""
        async def load():
            try:
                return (await self.get(f"/projects/{project_id}/versions.json")).get("versions", [])
            except ProxyError as exc:
                if exc.status in (403, 404):
                    return []
                raise
        return await self._cached(f"versions:{project_id}", load)

    async def versions(self) -> list[dict]:
        """All versions of all visible projects (one request only; used for fixVersion and sprint)."""
        gate = asyncio.Semaphore(8)

        async def one(project_id: int) -> list[dict]:
            async with gate:
                return await self.versions_of(project_id)

        projects = await self.projects()
        found: dict[int, dict] = {}
        for chunk in await asyncio.gather(*(one(p["id"]) for p in projects)):
            for v in chunk:
                found[v["id"]] = v
        return list(found.values())
