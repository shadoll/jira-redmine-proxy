"""FastAPI application: Jira Server REST API v2 facade over Redmine."""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import __version__, mapping, search
from .cache import TtlCache
from .config import Settings
from .errors import ProxyError
from .jql import parse_jql
from .redmine import RedmineSession
from .target import Resolver, check_host, default_resolver, parse_target, split_path

log = logging.getLogger("jira_redmine_proxy")

SERVER_VERSION = "9.12.0"
FIELDS = [
    {"id": "summary", "name": "Summary", "custom": False, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "string", "system": "summary"}},
    {"id": "status", "name": "Status", "custom": False, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "status", "system": "status"}},
    {"id": "assignee", "name": "Assignee", "custom": False, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "user", "system": "assignee"}},
    {"id": "fixVersions", "name": "Fix versions", "custom": False, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "array", "items": "version", "system": "fixVersions"}},
    {"id": "labels", "name": "Labels", "custom": False, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "array", "items": "string", "system": "labels"}},
    {"id": "customfield_10020", "name": "Sprint", "custom": True, "orderable": True, "navigable": True, "searchable": True,
     "schema": {"type": "array", "items": "json", "custom": "com.pyxis.greenhopper.jira:gh-sprint"}},
    {"id": "customfield_10016", "name": "Story point estimate", "custom": True, "orderable": True, "navigable": True,
     "searchable": True, "schema": {"type": "number", "custom": "com.pyxis.greenhopper.jira:jsw-story-points"}},
]


@dataclass
class Call:
    """Everything a handler needs for one request."""
    method: str
    query: dict[str, str]
    body: Any
    settings: Settings
    rm: RedmineSession
    self_base: str

    async def ctx(self) -> mapping.Ctx:
        return mapping.Ctx(self.self_base, self.settings, await self.rm.statuses(), await self.rm.projects())


Handler = Callable[[Call, re.Match], Awaitable[tuple[int, Any]]]
ROUTES: list[tuple[str, re.Pattern, Handler]] = []


def route(method: str, pattern: str):
    def deco(fn: Handler) -> Handler:
        ROUTES.append((method, re.compile(pattern + r"$"), fn))
        return fn
    return deco


def gate(enabled: bool, switch: str, what: str) -> None:
    if not enabled:
        raise ProxyError(403, f"{what} is disabled by the proxy configuration. Set {switch}=true to enable it.")


async def _issue(call: Call, key: str, include: str = "") -> tuple[mapping.Ctx, dict]:
    ident, number = mapping.parse_key(key)
    ctx = await call.ctx()
    params = {"include": include} if include else {}
    data = (await call.rm.get(f"/issues/{number}.json", **params))["issue"]
    # Modes prefix and id: the number is the only identity and the prefix text is ignored (old keys still work).
    # A bare number has no prefix to check.
    if call.settings.key_mode == "project" and ident and ctx.project_ident.get(data["project"]["id"], "").lower() != ident:
        raise ProxyError(404, "Issue does not exist or you do not have permission to see it.")
    return ctx, data


async def _load_sprints(call: Call, ctx: mapping.Ctx, raw_issues: list[dict]) -> None:
    """Load the version status for the issues that have a version (needed for the sprint state)."""
    if not call.settings.sprint_from_versions:
        return
    for pid in {i["project"]["id"] for i in raw_issues if i.get("fixed_version")}:
        for v in await call.rm.versions_of(pid):
            ctx.versions[v["id"]] = v


def _expand(call: Call) -> str:
    return call.query.get("expand", "")


# --- static and simple endpoints -------------------------------------------------------------

@route("GET", r"/rest/api/2/serverInfo")
async def server_info(call: Call, m: re.Match):
    return 200, {"baseUrl": call.self_base, "version": SERVER_VERSION, "versionNumbers": [9, 12, 0],
                 "deploymentType": "Server", "buildNumber": 912000, "serverTitle": "Redmine (via jira-redmine-proxy)"}


@route("GET", r"/rest/api/2/myself")
async def myself(call: Call, m: re.Match):
    return 200, mapping.user(None, await call.rm.me(), call.self_base)


@route("GET", r"/rest/api/2/project")
async def projects(call: Call, m: re.Match):
    ctx = await call.ctx()
    return 200, [ctx.project(p) for p in await call.rm.projects()]


@route("GET", r"/rest/api/2/project/([^/]+)/versions")
async def project_versions(call: Call, m: re.Match):
    project = await _project_ref(call, {"id": m.group(1)})
    data = await call.rm.get(f"/projects/{project['id']}/versions.json")
    return 200, [mapping.version(v, call.self_base) for v in data.get("versions", [])]


@route("GET", r"/rest/api/2/field")
async def fields(call: Call, m: re.Match):
    return 200, FIELDS


@route("GET", r"/rest/api/2/priority")
async def priorities(call: Call, m: re.Match):
    return 200, [mapping.priority(p) for p in await call.rm.priorities()]


@route("GET", r"/rest/api/2/status")
async def statuses(call: Call, m: re.Match):
    ctx = await call.ctx()
    return 200, [ctx.status(s) for s in await call.rm.statuses()]


@route("GET", r"/rest/api/2/filter/(?:favourite|my)")
async def filters(call: Call, m: re.Match):
    return 200, []


@route("GET", r"/rest/api/2/filter/search")
async def filter_search(call: Call, m: re.Match):
    return 200, {"startAt": 0, "maxResults": 50, "total": 0, "isLast": True, "values": []}


@route("GET", r"/rest/api/2/filter/[^/]+")
async def filter_one(call: Call, m: re.Match):
    raise ProxyError(404, "Saved filters are not supported by this proxy.")


@route("GET", r"/rest/agile/1\.0/board")
async def boards(call: Call, m: re.Match):
    return 200, {"maxResults": 50, "startAt": 0, "total": 0, "isLast": True, "values": []}


@route("GET", r"/rest/agile/1\.0/sprint/(\d+)")
async def sprint_get(call: Call, m: re.Match):
    if not call.settings.sprint_from_versions:
        raise ProxyError(404, "Sprints are not supported.")
    v = (await call.rm.get(f"/versions/{m.group(1)}.json"))["version"]
    return 200, mapping.sprint(v, call.self_base)


@route("GET", r"/rest/agile/1\.0/board/[^/]+/(?:sprint|epic|version)")
async def board_values(call: Call, m: re.Match):
    return 200, {"maxResults": 50, "startAt": 0, "total": 0, "isLast": True, "values": []}


@route("GET", r"/rest/agile/1\.0/(?:board/[^/]+|sprint/[^/]+)/(?:issue|backlog)")
async def board_issues(call: Call, m: re.Match):
    return 200, {"startAt": 0, "maxResults": 50, "total": 0, "issues": []}


# --- search and issues ------------------------------------------------------------------------

@route("POST", r"/rest/api/2/search")
async def search_post(call: Call, m: re.Match):
    body = call.body if isinstance(call.body, dict) else {}
    return await _search(call, body.get("jql"), body.get("startAt", 0), body.get("maxResults", 50), body.get("fields"))


@route("GET", r"/rest/api/2/search")
async def search_get(call: Call, m: re.Match):
    q = call.query
    return await _search(call, q.get("jql"), q.get("startAt", 0), q.get("maxResults", 50), q.get("fields"))


async def _search(call: Call, jql: str | None, start: Any, limit: Any, fields: Any):
    try:
        start, limit = max(int(start), 0), min(max(int(limit), 0), 100)
    except (TypeError, ValueError):
        raise ProxyError(400, "startAt and maxResults must be numbers.") from None
    if jql is not None and not isinstance(jql, str):
        raise ProxyError(400, "The field 'jql' must be a string.", {"jql": "must be a string"})
    try:
        ctx = await call.ctx()
        built = await search.build(call.rm, ctx, parse_jql(jql))
    except ProxyError as exc:
        if exc.status in (400, 404):
            # Diagnostic line: the JQL text and the error only. Never the key, a header or ticket text.
            log.warning("search refused (%s): %s | jql=%r", exc.status, exc.message, (jql or "")[:500])
        raise
    page = {"startAt": start, "maxResults": limit, "total": 0, "issues": []}
    if built.empty or limit == 0:
        return 200, page
    params = [("set_filter", "1"), ("offset", str(start)), ("limit", str(limit)), *built.params]
    data = await call.rm.request("GET", "/issues.json", params=params)
    page["total"] = data.get("total_count", len(data["issues"]))
    await _load_sprints(call, ctx, data["issues"])
    page["issues"] = [mapping.filter_fields(mapping.issue(ctx, i), fields) for i in data["issues"]]
    return 200, page


@route("GET", r"/rest/api/2/issue/([^/]+)")
async def issue_get(call: Call, m: re.Match):
    key = m.group(1)
    if key == "createmeta":
        return 200, {"projects": []}
    ctx, data = await _issue(call, key, "attachments")
    await _load_sprints(call, ctx, [data])
    return 200, mapping.filter_fields(mapping.issue(ctx, data, "renderedFields" in _expand(call)), call.query.get("fields"))


@route("GET", r"/rest/api/2/issue/([^/]+)/comment")
async def comments_get(call: Call, m: re.Match):
    ctx, data = await _issue(call, m.group(1), "journals")
    rendered = "renderedBody" in _expand(call)
    items = [mapping.comment(ctx, data["id"], j, rendered) for j in data.get("journals", []) if j.get("notes")]
    if call.query.get("orderBy", "created").lstrip("+") == "-created":
        items.reverse()
    return 200, {"startAt": 0, "maxResults": len(items) or 100, "total": len(items), "comments": items}


@route("POST", r"/rest/api/2/issue/([^/]+)/comment")
async def comment_add(call: Call, m: re.Match):
    text = call.body.get("body") if isinstance(call.body, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise ProxyError(400, "The comment body is required.", {"body": "Comment body can not be empty!"})
    ctx, data = await _issue(call, m.group(1))
    await call.rm.request("PUT", f"/issues/{data['id']}.json", json={"issue": {"notes": text}})
    fresh = (await call.rm.get(f"/issues/{data['id']}.json", include="journals"))["issue"]
    notes = [j for j in fresh.get("journals", []) if j.get("notes")]
    journal = notes[-1] if notes else {"id": 0, "notes": text, "user": await call.rm.me(), "created_on": fresh.get("updated_on")}
    return 201, mapping.comment(ctx, data["id"], journal)


@route("GET", r"/rest/api/2/issue/([^/]+)/transitions")
async def transitions_get(call: Call, m: re.Match):
    ctx, data = await _issue(call, m.group(1), "allowed_statuses")
    allowed = data.get("allowed_statuses") or await call.rm.statuses()
    items = []
    for s in allowed:
        if s["id"] == data["status"]["id"]:
            continue
        to = ctx.status(ctx.statuses.get(s["id"], s))
        items.append({"id": str(s["id"]), "name": s["name"], "to": to, "hasScreen": False, "isGlobal": False,
                      "isInitial": False, "isConditional": False, "fields": {}})
    return 200, {"expand": "transitions", "transitions": items}


@route("POST", r"/rest/api/2/issue/([^/]+)/transitions")
async def transition_do(call: Call, m: re.Match):
    body = call.body if isinstance(call.body, dict) else {}
    tid = str((body.get("transition") or {}).get("id", ""))
    if not tid.isdigit():
        raise ProxyError(400, "A numeric transition id is required.")
    ctx, data = await _issue(call, m.group(1))
    issue_body: dict[str, Any] = {"status_id": int(tid)}
    try:
        notes = body["update"]["comment"][0]["add"]["body"]
        if isinstance(notes, str) and notes.strip():
            issue_body["notes"] = notes
    except (KeyError, IndexError, TypeError):
        pass
    await call.rm.request("PUT", f"/issues/{data['id']}.json", json={"issue": issue_body})
    return 204, None


@route("PUT", r"/rest/api/2/issue/([^/]+)/assignee")
async def assignee_put(call: Call, m: re.Match):
    gate(call.settings.allow_assignee_change, "ALLOW_ASSIGNEE_CHANGE", "Changing the assignee")
    _, data = await _issue(call, m.group(1))
    await call.rm.request("PUT", f"/issues/{data['id']}.json", json={"issue": {"assigned_to_id": _assignee_id(call.body)}})
    return 204, None


def _assignee_id(value: Any) -> str | int:
    if not value:
        return ""
    ref = value.get("accountId") or value.get("key") or value.get("name") if isinstance(value, dict) else None
    if ref is None:
        return ""
    if not str(ref).isdigit():
        raise ProxyError(400, "The assignee must be the numeric Redmine user id, as listed by user/assignable/search.")
    return int(ref)


@route("PUT", r"/rest/api/2/issue/([^/]+)")
async def issue_put(call: Call, m: re.Match):
    body = call.body if isinstance(call.body, dict) else {}
    fields_in = body.get("fields") or {}
    update_in = body.get("update") or {}
    s = call.settings
    changes: dict[str, Any] = {}
    for name, value in fields_in.items():
        if name == "summary":
            gate(s.allow_title_change, "ALLOW_TITLE_CHANGE", "Changing the title")
            changes["subject"] = value
        elif name == "priority":
            gate(s.allow_priority_change, "ALLOW_PRIORITY_CHANGE", "Changing the priority")
            pid = (value or {}).get("id")
            if pid is None or not str(pid).isdigit():
                raise ProxyError(400, "The priority needs a numeric id.")
            changes["priority_id"] = int(pid)
        elif name == "assignee":
            gate(s.allow_assignee_change, "ALLOW_ASSIGNEE_CHANGE", "Changing the assignee")
            changes["assigned_to_id"] = _assignee_id(value)
        elif name == "labels":
            gate(s.allow_label_change, "ALLOW_LABEL_CHANGE", "Changing the labels")
            raise ProxyError(400, "Redmine has no labels. This version does not support label changes.")
        else:
            raise ProxyError(400, f"Changing the field '{name}' is not supported by this proxy.", {name: "not supported"})
    if "labels" in update_in:
        gate(s.allow_label_change, "ALLOW_LABEL_CHANGE", "Changing the labels")
        raise ProxyError(400, "Redmine has no labels. This version does not support label changes.")
    if update_in:
        raise ProxyError(400, "The 'update' operations are not supported by this proxy.")
    if not changes:
        return 204, None
    _, data = await _issue(call, m.group(1))
    await call.rm.request("PUT", f"/issues/{data['id']}.json", json={"issue": changes})
    return 204, None


@route("POST", r"/rest/api/2/issue")
async def issue_create(call: Call, m: re.Match):
    gate(call.settings.allow_create, "ALLOW_CREATE", "Creating an issue")
    f = (call.body or {}).get("fields", {}) if isinstance(call.body, dict) else {}
    if "assignee" in f:
        gate(call.settings.allow_assignee_change, "ALLOW_ASSIGNEE_CHANGE", "Setting the assignee")
    if "priority" in f:
        gate(call.settings.allow_priority_change, "ALLOW_PRIORITY_CHANGE", "Setting the priority")
    if f.get("labels"):
        gate(call.settings.allow_label_change, "ALLOW_LABEL_CHANGE", "Setting the labels")
        raise ProxyError(400, "Redmine has no labels. This version does not support labels.")
    project = await _project_ref(call, f.get("project") or {})
    if not f.get("summary") or not str((f.get("issuetype") or {}).get("id", "")).isdigit():
        raise ProxyError(400, "The fields 'summary' and 'issuetype.id' are required.")
    issue: dict[str, Any] = {"project_id": project["id"], "tracker_id": int(f["issuetype"]["id"]), "subject": f["summary"],
                             "description": f.get("description") or ""}
    if "priority" in f:
        issue["priority_id"] = int(f["priority"]["id"])
    if "assignee" in f:
        issue["assigned_to_id"] = _assignee_id(f["assignee"])
    created = (await call.rm.request("POST", "/issues.json", json={"issue": issue}))["issue"]
    ctx = await call.ctx()
    key = ctx.key(created["project"]["id"], created["id"])
    return 201, {"id": str(created["id"]), "key": key, "self": f"{call.self_base}/rest/api/2/issue/{created['id']}"}


async def _project_ref(call: Call, ref: dict) -> dict:
    wanted = str(ref.get("id") or ref.get("key") or "").lower()
    for p in await call.rm.projects():
        if wanted in (str(p["id"]), p["identifier"].lower()):
            return p
    raise ProxyError(400, "The project does not exist or you cannot see it.", {"project": "project is required"})


@route("GET", r"/rest/api/2/issue/createmeta/([^/]+)/issuetypes")
async def createmeta_types(call: Call, m: re.Match):
    project = await _project_ref(call, {"id": m.group(1)})
    detail = (await call.rm.get(f"/projects/{project['id']}.json", include="trackers"))["project"]
    types = [{"id": str(t["id"]), "name": t["name"], "subtask": False} for t in detail.get("trackers", [])]
    return 200, {"startAt": 0, "maxResults": 100, "total": len(types), "isLast": True, "issueTypes": types}


@route("GET", r"/rest/api/2/issue/createmeta/([^/]+)/issuetypes/([^/]+)")
async def createmeta_fields(call: Call, m: re.Match):
    prios = [mapping.priority(p) for p in await call.rm.priorities()]
    fields = [
        {"fieldId": "summary", "name": "Summary", "required": True, "schema": {"type": "string", "system": "summary"}, "operations": ["set"]},
        {"fieldId": "description", "name": "Description", "required": False, "schema": {"type": "string", "system": "description"}, "operations": ["set"]},
        {"fieldId": "priority", "name": "Priority", "required": False, "schema": {"type": "priority", "system": "priority"},
         "operations": ["set"], "allowedValues": prios},
    ]
    return 200, {"startAt": 0, "maxResults": 100, "total": len(fields), "isLast": True, "fields": fields}


# --- users ------------------------------------------------------------------------------------

@route("GET", r"/rest/api/2/user/(?:assignable/)?search")
async def user_search(call: Call, m: re.Match):
    q = call.query
    term = (q.get("query") or q.get("username") or "").lower()
    project_id = None
    if q.get("issueKey"):
        _, data = await _issue(call, q["issueKey"])
        project_id = data["project"]["id"]
    elif q.get("project") or q.get("projectKey"):
        project_id = (await _project_ref(call, {"key": q.get("project") or q.get("projectKey")}))["id"]
    if project_id is None:
        people = [await call.rm.me()]
        users = [mapping.user(None, p, call.self_base) for p in people]
    else:
        members = await call.rm.members(project_id)
        seen: dict[int, dict] = {}
        for item in members:
            if item.get("user"):
                seen[item["user"]["id"]] = item["user"]
        users = [mapping.user(None, u, call.self_base) for u in seen.values()]
    max_results = int(q.get("maxResults", 50) or 50)
    return 200, [u for u in users if not term or term in u["displayName"].lower() or term == u["name"]][:max_results]


# --- application factory ------------------------------------------------------------------

def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None,
               resolver: Resolver = default_resolver, clock: Callable[[], float] = time.monotonic) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full URLs (host and search text)
    state: dict[str, httpx.AsyncClient] = {}
    cache = TtlCache(settings.cache_enabled, {"lookups": settings.cache_ttl_lookups, "users": settings.cache_ttl_users},
                     settings.cache_max_entries, clock)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        if "http" in state:
            await state["http"].aclose()

    app = FastAPI(title="jira-redmine-proxy", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def client() -> httpx.AsyncClient:
        if "http" not in state:
            state["http"] = httpx.AsyncClient(transport=transport, follow_redirects=False)
        return state["http"]

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "version": __version__, "allowedHostsConfigured": bool(settings.allowed_hosts), "cache": cache.stats()}

    @app.get("/{full_path:path}/browse/{key}", include_in_schema=False)
    async def browse(full_path: str, key: str) -> Response:
        """Browser link 'Open in Jira': redirect to the Redmine issue page. No token needed."""
        try:
            base_url = parse_target(full_path)
            await check_host(base_url, settings, resolver)
            _, number = mapping.parse_key(key)
        except ProxyError as exc:
            text = "Issue does not exist." if exc.status == 404 else exc.message
            return Response(text, status_code=exc.status if exc.status != 400 else 404, media_type="text/plain")
        return Response(status_code=302, headers={"Location": f"{base_url}/issues/{number}"})

    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def dispatch(full_path: str, request: Request) -> Response:
        path = "/" + full_path
        status = 500
        try:
            parts = split_path(path)
            if parts is None:
                raise ProxyError(404, "Unknown path. Use <proxy>/<redmine-url>/rest/api/2/...")
            raw_target, api_path = parts
            base_url = parse_target(raw_target)
            await check_host(base_url, settings, resolver)
            auth = request.headers.get("authorization", "")
            scheme, _, token = auth.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                raise ProxyError(401, "Send the Redmine API key as 'Authorization: Bearer <key>'.")
            body = None
            raw = await request.body()
            if raw.strip():
                try:
                    body = json.loads(raw)
                except ValueError:
                    raise ProxyError(400, "The request body is not valid JSON.") from None
            query = {k: v[-1] for k, v in parse_qs(request.url.query).items()}
            self_base = f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}{raw_target}"
            call = Call(request.method, query, body, settings,
                        RedmineSession(client(), settings, resolver, base_url, token.strip(), cache), self_base)
            for method, pattern, handler in ROUTES:
                match = pattern.match(api_path)
                if method == request.method and match:
                    status, payload = await handler(call, match)
                    return Response(status_code=status) if payload is None else JSONResponse(payload, status_code=status)
            raise ProxyError(404, f"The endpoint {request.method} {api_path} is not supported by this proxy.")
        except ProxyError as exc:
            status = exc.status
            return JSONResponse(exc.body(), status_code=exc.status)
        except Exception:
            log.exception("Unhandled error")
            return JSONResponse({"errorMessages": ["Internal proxy error."], "errors": {}}, status_code=500)
        finally:
            log.info("%s %s -> %s", request.method, urlsplit(path).path.split("/rest/")[-1] if "/rest/" in path else "-", status)

    return app
