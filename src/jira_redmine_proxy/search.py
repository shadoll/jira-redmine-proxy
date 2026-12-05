"""Translate a parsed JQL query into Redmine /issues.json parameters."""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import ProxyError, UnsupportedJql
from .jql import Clause, Query, Value
from .mapping import CATEGORY_ALIASES, Ctx, parse_key
from .redmine import RedmineSession

SORT = {
    "updated": "updated_on", "updatedDate": "updated_on", "created": "created_on", "createdDate": "created_on",
    "priority": "priority", "key": "id", "issuekey": "id", "id": "id", "status": "status",
    "summary": "subject", "assignee": "assigned_to", "reporter": "author", "project": "project",
}
SORT = {k.lower(): v for k, v in SORT.items()}
SET_FIELDS = {"status", "statuscategory", "project"}
POSITIVE = {"=", "in"}
NEGATIVE = {"!=", "not in"}
USER_FIELDS = {"assignee": "assigned_to_id", "reporter": "author_id"}


@dataclass
class Built:
    params: list[tuple[str, str]] = field(default_factory=list)
    empty: bool = False  # the filters cannot match any issue


def _add(built: Built, name: str, op: str, values: list[str] | None = None) -> None:
    built.params.append(("f[]", name))
    built.params.append((f"op[{name}]", op))
    for v in values or []:
        built.params.append((f"v[{name}][]", v))


def _unsupported(clause: Clause) -> UnsupportedJql:
    return UnsupportedJql(f"JQL clause on field '{clause.field}' with operator '{clause.op}' is not supported by this proxy.")


def _check_op(clause: Clause, allowed: set[str]) -> None:
    if clause.op not in allowed:
        raise _unsupported(clause)


async def _user_ids(rm: RedmineSession, clause: Clause) -> list[str]:
    ids: list[str] = []
    for value in clause.values:
        if value.kind == "func":
            if value.text.lower() != "currentuser()":
                raise UnsupportedJql(f"JQL function '{value.text}' is not supported.")
            ids.append("me")
        elif value.text.isdigit():
            ids.append(value.text)
        else:
            me = await rm.me()
            names = {str(me.get("login", "")).lower(), f"{me.get('firstname', '')} {me.get('lastname', '')}".strip().lower()}
            if value.text.lower() in names:
                ids.append("me")
            else:
                raise UnsupportedJql(
                    f"Cannot resolve user '{value.text}'. Use currentUser() or the numeric Redmine user id."
                )
    return ids


async def build(rm: RedmineSession, ctx: Ctx, query: Query) -> Built:
    built = Built()
    used: set[str] = set()
    status_ids: set[int] | None = None
    project_ids: set[int] | None = None
    statuses = await rm.statuses()
    all_status = {s["id"] for s in statuses}

    def intersect(current: set[int] | None, positive: bool, chosen: set[int], universe: set[int]) -> set[int]:
        chosen = chosen if positive else universe - chosen
        return chosen if current is None else current & chosen

    for clause in query.clauses:
        name = clause.field
        if name in USER_FIELDS:
            target = USER_FIELDS[name]
            if target in used:
                raise UnsupportedJql(f"Only one JQL clause for '{name}' is supported.")
            used.add(target)
            if clause.op in ("is empty", "is not empty"):
                if name == "reporter":
                    raise _unsupported(clause)
                _add(built, target, "!*" if clause.op == "is empty" else "*")
                continue
            _check_op(clause, POSITIVE | NEGATIVE)
            _add(built, target, "=" if clause.op in POSITIVE else "!", await _user_ids(rm, clause))
        elif name in ("status", "statuscategory"):
            _check_op(clause, POSITIVE | NEGATIVE)
            chosen: set[int] = set()
            for value in clause.values:
                chosen |= _status_matches(ctx, statuses, name, value)
            status_ids = intersect(status_ids, clause.op in POSITIVE, chosen, all_status)
        elif name == "project":
            _check_op(clause, POSITIVE | NEGATIVE)
            projects = await rm.projects()
            chosen = {_project_id(projects, value.text) for value in clause.values}
            project_ids = intersect(project_ids, clause.op in POSITIVE, chosen, {p["id"] for p in projects})
        elif name in ("key", "issuekey", "issue", "id"):
            _check_op(clause, POSITIVE | NEGATIVE)
            if "issue_id" in used:
                raise UnsupportedJql("Only one JQL clause for 'key' is supported.")
            used.add("issue_id")
            numbers: list[str] = []
            keyed: set[int] = set()
            projects = await rm.projects()
            by_ident = {p["identifier"].lower(): p["id"] for p in projects}
            for value in clause.values:
                ident, number = parse_key(value.text)
                numbers.append(str(number))
                if ctx.settings.key_mode != "project" or not ident:
                    continue  # the number is the only identity; the prefix text is ignored
                if ident in by_ident:
                    keyed.add(by_ident[ident])
                elif clause.op in POSITIVE:
                    built.empty = True
            if clause.op in POSITIVE and keyed:
                project_ids = intersect(project_ids, True, keyed, {p["id"] for p in projects})
            _add(built, "issue_id", "=" if clause.op in POSITIVE else "!", [",".join(numbers)])
        elif name == "fixversion" or (name == "sprint" and ctx.settings.sprint_from_versions):
            if "fixed_version_id" in used:
                raise UnsupportedJql("Only one JQL clause for 'fixVersion' or 'sprint' is supported.")
            used.add("fixed_version_id")
            await _version_clause(rm, built, clause, sprint=name == "sprint")
        elif name in ("text", "summary"):
            _check_op(clause, {"~", "!~"})
            if "subject" in used:
                raise UnsupportedJql("Only one JQL clause for 'text' or 'summary' is supported.")
            used.add("subject")
            term = clause.values[0].text.replace("*", "").replace("?", "").strip()
            if not term:
                raise UnsupportedJql("The JQL text search term is empty.")
            _add(built, "subject", clause.op, [term])
        elif name == "priority":
            _check_op(clause, POSITIVE | NEGATIVE)
            if "priority_id" in used:
                raise UnsupportedJql("Only one JQL clause for 'priority' is supported.")
            used.add("priority_id")
            _add(built, "priority_id", "=" if clause.op in POSITIVE else "!",
                 await _lookup(await rm.priorities(), clause, "priority"))
        elif name in ("issuetype", "type"):
            _check_op(clause, POSITIVE | NEGATIVE)
            if "tracker_id" in used:
                raise UnsupportedJql("Only one JQL clause for 'issuetype' is supported.")
            used.add("tracker_id")
            _add(built, "tracker_id", "=" if clause.op in POSITIVE else "!",
                 await _lookup(await rm.trackers(), clause, "issuetype"))
        else:
            raise UnsupportedJql(f"JQL field '{clause.field}' is not supported by this proxy.")

    if status_ids is not None and not status_ids:
        built.empty = True
    if project_ids is not None and not project_ids:
        built.empty = True
    if status_ids is None or status_ids == all_status:
        _add(built, "status_id", "*")
    else:
        _add(built, "status_id", "=", [str(i) for i in sorted(status_ids)])
    if project_ids is not None:
        _add(built, "project_id", "=", [str(i) for i in sorted(project_ids)])

    sort: list[str] = []
    for name, desc in query.order:
        if name not in SORT:
            raise UnsupportedJql(f"JQL 'ORDER BY {name}' is not supported by this proxy.")
        sort.append(SORT[name] + (":desc" if desc else ""))
    built.params.append(("sort", ",".join(sort) or "updated_on:desc"))
    return built


def _project_id(projects: list[dict], text: str) -> int:
    """Match a project by identifier (any case), then by numeric id, then by a unique name."""
    wanted = text.strip().lower()
    for p in projects:
        if str(p.get("identifier", "")).lower() == wanted:
            return p["id"]
    for p in projects:
        if str(p["id"]) == wanted:
            return p["id"]
    named = [p["id"] for p in projects if str(p.get("name", "")).strip().lower() == wanted]
    if len(named) == 1:
        return named[0]
    if named:
        raise ProxyError(400, f"The value '{text}' matches more than one project name. Use the project key.",
                         {"project": "ambiguous project name"})
    raise ProxyError(400, f"The value '{text}' does not exist for the field 'project'.", {"project": "unknown project"})


def _status_matches(ctx: Ctx, statuses: list[dict], name: str, value: Value) -> set[int]:
    if name == "statuscategory":
        key = CATEGORY_ALIASES.get(value.text.lower())
        if key is None:
            raise ProxyError(400, f"The value '{value.text}' does not exist for the field 'statusCategory'.")
        return {s["id"] for s in statuses if ctx.category_key(s) == key}
    match = ctx.status_by_name.get(value.text.lower())
    if match is None:
        raise ProxyError(400, f"The value '{value.text}' does not exist for the field 'status'.")
    return {match["id"]}


async def _lookup(items: list[dict], clause: Clause, label: str) -> list[str]:
    by_name = {i["name"].lower(): str(i["id"]) for i in items}
    by_id = {str(i["id"]) for i in items}
    out = []
    for value in clause.values:
        found = by_name.get(value.text.lower()) or (value.text if value.text in by_id else None)
        if found is None:
            raise ProxyError(400, f"The value '{value.text}' does not exist for the field '{label}'.")
        out.append(found)
    return out


async def _version_clause(rm: RedmineSession, built: Built, clause: Clause, sprint: bool) -> None:
    label = "sprint" if sprint else "fixVersion"
    if clause.op in ("is empty", "is not empty"):
        _add(built, "fixed_version_id", "!*" if clause.op == "is empty" else "*")
        return
    _check_op(clause, POSITIVE | NEGATIVE)
    versions = await rm.versions()
    ids: list[str] = []
    for value in clause.values:
        if value.kind == "func":
            func = value.text.lower()
            states = {"opensprints()": ("open", "locked"), "closedsprints()": ("closed",), "futuresprints()": ()}
            if not sprint or func not in states:
                raise UnsupportedJql(f"JQL function '{value.text}' is not supported.")
            ids.extend(str(v["id"]) for v in versions if v.get("status") in states[func])
            continue
        found = [str(v["id"]) for v in versions if v["name"].lower() == value.text.lower() or str(v["id"]) == value.text]
        if not found:
            raise ProxyError(400, f"The value '{value.text}' does not exist for the field '{label}'.")
        ids.extend(found)
    if not ids:
        if clause.op in POSITIVE:
            built.empty = True  # nothing can match; a negative clause with no ids matches everything
        return
    _add(built, "fixed_version_id", "=" if clause.op in POSITIVE else "!", ids)
