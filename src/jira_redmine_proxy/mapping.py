"""Shape functions: Redmine JSON -> Jira Server JSON."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any

from .config import Settings
from .errors import ProxyError

CATEGORIES = {
    "new": {"id": 2, "key": "new", "name": "To Do", "colorName": "blue-gray"},
    "indeterminate": {"id": 4, "key": "indeterminate", "name": "In Progress", "colorName": "yellow"},
    "done": {"id": 3, "key": "done", "name": "Done", "colorName": "green"},
}
CATEGORY_ALIASES = {
    "done": "done", "complete": "done",
    "to do": "new", "todo": "new", "new": "new",
    "in progress": "indeterminate", "indeterminate": "indeterminate",
}
_KEY = re.compile(r"^(?:([A-Za-z0-9][A-Za-z0-9_\-]*)-)?(\d+)$")


def parse_key(key: str) -> tuple[str, int]:
    """'PROJ-123' -> ('proj', 123); '123' -> ('', 123). Raise 404 for a bad key."""
    match = _KEY.match(key)
    if not match:
        raise ProxyError(404, "Issue does not exist or you do not have permission to see it.")
    return (match.group(1) or "").lower(), int(match.group(2))


def jira_time(value: str | None) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000+0000")


class Ctx:
    """Data needed to build Jira objects (links, status categories, project keys)."""

    def __init__(self, self_base: str, settings: Settings, statuses: list[dict], projects: list[dict]):
        self.self_base = self_base.rstrip("/")
        self.settings = settings
        self.statuses = {s["id"]: s for s in statuses}
        self.status_by_name = {s["name"].lower(): s for s in statuses}
        self.project_ident = {p["id"]: p.get("identifier", "") for p in projects}
        self.versions: dict[int, dict] = {}  # filled by the handler for the sprint field

    def category_key(self, status: dict) -> str:
        known = self.statuses.get(status.get("id"), status)
        if known.get("is_closed"):
            return "done"
        return self.settings.status_categories.get(str(known.get("name", "")).lower(), self.settings.default_status_category)

    def status(self, status: dict) -> dict:
        return {
            "self": f"{self.self_base}/rest/api/2/status/{status['id']}",
            "id": str(status["id"]), "name": status["name"],
            "statusCategory": CATEGORIES[self.category_key(status)],
        }

    def project(self, project: dict) -> dict:
        ident = project.get("identifier") or self.project_ident.get(project["id"], str(project["id"]))
        return {
            "self": f"{self.self_base}/rest/api/2/project/{project['id']}",
            "id": str(project["id"]), "key": ident.upper(), "name": project.get("name", ident),
            "projectTypeKey": "software",
        }

    def key(self, project_id: int, issue_id: int) -> str:
        if self.settings.key_mode == "id":
            return str(issue_id)
        if self.settings.key_mode == "prefix":
            return f"{self.settings.key_prefix}-{issue_id}"
        return f"{self.project_ident.get(project_id, str(project_id)).upper()}-{issue_id}"


def user(ctx: Ctx | None, data: dict | None, base: str = "") -> dict | None:
    if not data:
        return None
    uid = str(data["id"])
    name = data.get("name") or " ".join(x for x in (data.get("firstname"), data.get("lastname")) if x) or data.get("login", uid)
    return {
        "self": f"{base}/rest/api/2/user?username={uid}",
        "name": uid, "key": uid, "accountId": uid, "displayName": name,
        "emailAddress": data.get("mail", ""), "active": data.get("status", 1) == 1,
        "avatarUrls": {"48x48": ""}, "timeZone": "UTC",
    }


def priority(data: dict | None) -> dict | None:
    if not data:
        return None
    return {"id": str(data["id"]), "name": data["name"]}


def hours_to_seconds(hours: Any) -> int | None:
    return None if hours is None else int(round(float(hours) * 3600))


def issue(ctx: Ctx, rm: dict, rendered: bool = False) -> dict:
    project = rm["project"]
    key = ctx.key(project["id"], rm["id"])
    base = ctx.self_base
    estimate = rm.get("estimated_hours")
    remaining = None if estimate is None else max(float(estimate) - float(rm.get("spent_hours") or 0), 0)
    fields: dict[str, Any] = {
        "summary": rm.get("subject", ""),
        "project": ctx.project(project),
        "issuetype": {"id": str(rm["tracker"]["id"]), "name": rm["tracker"]["name"], "subtask": False},
        "status": ctx.status(rm["status"]),
        "assignee": user(ctx, rm.get("assigned_to"), base),
        "reporter": user(ctx, rm.get("author"), base),
        "priority": priority(rm.get("priority")),
        "labels": [],
        "fixVersions": [version(rm["fixed_version"], base)] if rm.get("fixed_version") else [],
        "created": jira_time(rm.get("created_on")),
        "updated": jira_time(rm.get("updated_on")),
        "description": rm.get("description") or "",
        "attachment": [attachment(a, base) for a in rm.get("attachments", [])],
        "timeoriginalestimate": hours_to_seconds(estimate),
        "timeestimate": hours_to_seconds(remaining),
        "customfield_10020": None,
        "customfield_10016": None,
    }
    if ctx.settings.sprint_from_versions and rm.get("fixed_version"):
        fv = rm["fixed_version"]
        fields["customfield_10020"] = [sprint(ctx.versions.get(fv["id"], fv), base, project["id"])]
    if rm.get("parent"):
        fields["parent"] = {"id": str(rm["parent"]["id"]), "key": ctx.key(project["id"], rm["parent"]["id"]),
                            "fields": {"summary": ""}}
    result: dict[str, Any] = {"id": str(rm["id"]), "key": key, "self": f"{base}/rest/api/2/issue/{rm['id']}", "fields": fields}
    if rendered:
        result["renderedFields"] = {"description": "<p>" + html.escape(fields["description"]).replace("\n", "<br/>") + "</p>"}
    return result


def version(v: dict, base: str) -> dict:
    result = {"self": f"{base}/rest/api/2/version/{v['id']}", "id": str(v["id"]), "name": v["name"], "archived": v.get("status") == "closed"}
    if v.get("description"):
        result["description"] = v["description"]
    if v.get("due_date"):
        result["releaseDate"] = v["due_date"]
    return result


def sprint_state(status: str | None) -> str:
    return "closed" if status == "closed" else "active"


def sprint(v: dict, base: str, board_id: int | None = None) -> dict:
    result = {"id": v["id"], "self": f"{base}/rest/agile/1.0/sprint/{v['id']}", "state": sprint_state(v.get("status")),
              "name": v["name"]}
    if board_id is not None:
        result["boardId"] = board_id
    if v.get("due_date"):
        result["endDate"] = f"{v['due_date']}T00:00:00.000Z"
    return result


def attachment(a: dict, base: str) -> dict:
    return {
        "self": f"{base}/rest/api/2/attachment/{a['id']}", "id": str(a["id"]), "filename": a.get("filename", ""),
        "author": user(None, a.get("author"), base), "created": jira_time(a.get("created_on")),
        "size": a.get("filesize", 0), "mimeType": a.get("content_type", "application/octet-stream"),
        "content": a.get("content_url", ""),
    }


def comment(ctx: Ctx, issue_id: int, journal: dict, rendered: bool = False) -> dict:
    body = journal.get("notes") or ""
    created = jira_time(journal.get("created_on"))
    result = {
        "self": f"{ctx.self_base}/rest/api/2/issue/{issue_id}/comment/{journal['id']}",
        "id": str(journal["id"]), "author": user(ctx, journal.get("user"), ctx.self_base),
        "body": body, "created": created, "updated": created,
    }
    if rendered:
        result["renderedBody"] = "<p>" + html.escape(body).replace("\n", "<br/>") + "</p>"
    return result


def filter_fields(item: dict, requested: str | list[str] | None) -> dict:
    """Keep only the requested keys in item['fields'] (Jira 'fields' parameter)."""
    if not requested:
        return item
    names = [n.strip() for n in (requested.split(",") if isinstance(requested, str) else requested) if n.strip()]
    if not names or any(n in ("*all", "*navigable") for n in names):
        return item
    wanted = {n for n in names if not n.startswith("-")}
    dropped = {n[1:] for n in names if n.startswith("-")}
    fields = {k: v for k, v in item["fields"].items() if (k in wanted if wanted else True) and k not in dropped}
    return {**item, "fields": fields}
