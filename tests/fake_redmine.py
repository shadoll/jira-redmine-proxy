"""A small in-memory fake Redmine (test double). It implements only what the proxy calls."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

API_KEY = "test-key-0001"


def build() -> FastAPI:
    app = FastAPI()
    seen_keys: list[str | None] = []
    app.state.seen_keys = seen_keys
    calls: list[str] = []
    app.state.calls = calls
    me = {"id": 1, "login": "tester", "firstname": "Test", "lastname": "User", "mail": "tester@example.com", "status": 1}
    users = {1: {"id": 1, "name": "Test User"}, 2: {"id": 2, "name": "Anna Example"}}
    statuses = [
        {"id": 1, "name": "New", "is_closed": False},
        {"id": 2, "name": "In Progress", "is_closed": False},
        {"id": 3, "name": "Review", "is_closed": False},
        {"id": 5, "name": "Closed", "is_closed": True},
    ]
    projects = [
        {"id": 10, "identifier": "proj", "name": "Project One"},
        {"id": 11, "identifier": "demo", "name": "Demo Project"},
    ]
    prios = [{"id": 1, "name": "Low"}, {"id": 2, "name": "Normal"}, {"id": 3, "name": "High"}]
    trackers = [{"id": 1, "name": "Bug"}, {"id": 2, "name": "Feature"}]
    versions = [
        {"id": 1, "project": {"id": 10}, "name": "Release 1", "status": "open", "due_date": "2026-12-31", "description": "First"},
        {"id": 2, "project": {"id": 11}, "name": "Release 2", "status": "closed"},
    ]
    issues: dict[int, dict] = {}

    def make(i, project, subject, status, assignee, prio=2, tracker=1):
        issues[i] = {
            "id": i, "project": {"id": project, "name": "x"}, "tracker": trackers[tracker - 1],
            "status": next(s for s in statuses if s["id"] == status),
            "priority": next(p for p in prios if p["id"] == prio),
            "author": users[1], "assigned_to": users.get(assignee) if assignee else None,
            "subject": subject, "description": f"Description of {subject}",
            "estimated_hours": 2.0, "spent_hours": 0.5,
            "created_on": "2026-11-01T10:00:00Z", "updated_on": "2026-11-29T10:00:00Z",
            "journals": [], "attachments": [],
        }

    make(1, 10, "Fix login redirect", 1, 1, 3, 1)
    make(2, 10, "Add export to CSV", 2, 2, 2, 2)
    make(3, 10, "Update docs", 3, None, 1)
    make(4, 11, "Refactor cache layer", 2, 1)
    make(5, 11, "Old task already done", 5, 1)
    for iid, vid in ((1, 1), (2, 1), (4, 2)):
        issues[iid]["fixed_version"] = {"id": vid, "name": versions[vid - 1]["name"]}
    app.state.issues = issues
    app.state.projects = projects
    app.state.statuses = statuses
    app.state.make = make
    app.state.next_id = [6]
    app.state.puts = []

    @app.middleware("http")
    async def auth(request: Request, call_next):
        key = request.headers.get("x-redmine-api-key")
        seen_keys.append(key)
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path.startswith("/redirect"):
            return await call_next(request)
        if key != API_KEY:
            return JSONResponse({"errors": ["unauthorized"]}, status_code=401)
        return await call_next(request)

    @app.get("/redirect/users/current.json")
    async def redirect_other():
        return RedirectResponse("https://evil.example.net/users/current.json", status_code=302)

    @app.get("/users/current.json")
    async def current():
        return {"user": me}

    @app.get("/issue_statuses.json")
    async def get_statuses():
        return {"issue_statuses": statuses}

    @app.get("/projects.json")
    async def get_projects(offset: int = 0, limit: int = 25):
        return {"projects": projects[offset:offset + limit], "total_count": len(projects), "offset": offset, "limit": limit}

    @app.get("/projects/{pid}.json")
    async def get_project(pid: int):
        project = next(p for p in projects if p["id"] == pid)
        return {"project": {**project, "trackers": trackers}}

    @app.get("/versions/{vid}.json")
    async def get_version(vid: int):
        found = next((v for v in versions if v["id"] == vid), None)
        return {"version": found} if found else JSONResponse({}, status_code=404)

    @app.get("/projects/{pid}/versions.json")
    async def get_versions(pid: int):
        if pid == 14:
            return JSONResponse({"errors": ["forbidden"]}, status_code=403)
        mine = [v for v in versions if v["project"]["id"] == pid]
        return {"versions": mine, "total_count": len(mine)}

    @app.get("/projects/{pid}/memberships.json")
    async def memberships(pid: int):
        items = [{"id": 1, "user": users[1]}, {"id": 2, "user": users[2]}, {"id": 3, "group": {"id": 9, "name": "g"}}]
        return {"memberships": items, "total_count": 3, "offset": 0, "limit": 100}

    @app.get("/enumerations/issue_priorities.json")
    async def get_prios():
        return {"issue_priorities": prios}

    @app.get("/trackers.json")
    async def get_trackers():
        return {"trackers": trackers}

    def matches(issue: dict, filters: dict[str, tuple[str, list[str]]]) -> bool:
        for name, (op, values) in filters.items():
            flat = [x for v in values for x in v.split(",")]
            if name == "status_id":
                ok = op == "*" or (op == "=" and str(issue["status"]["id"]) in flat)
            elif name == "assigned_to_id":
                who = issue["assigned_to"]["id"] if issue["assigned_to"] else None
                if op == "!*":
                    ok = who is None
                elif op == "*":
                    ok = who is not None
                else:
                    wanted = [str(me["id"]) if x == "me" else x for x in flat]
                    ok = (str(who) in wanted) == (op == "=")
            elif name == "author_id":
                wanted = [str(me["id"]) if x == "me" else x for x in flat]
                ok = (str(issue["author"]["id"]) in wanted) == (op == "=")
            elif name == "subject":
                ok = (flat[0].lower() in issue["subject"].lower()) == (op == "~")
            elif name == "issue_id":
                ok = (str(issue["id"]) in flat) == (op == "=")
            elif name == "project_id":
                ok = (str(issue["project"]["id"]) in flat) == (op == "=")
            elif name == "priority_id":
                ok = (str(issue["priority"]["id"]) in flat) == (op == "=")
            elif name == "fixed_version_id":
                has = issue.get("fixed_version", {}).get("id")
                if op == "*":
                    ok = has is not None
                elif op == "!*":
                    ok = has is None
                else:
                    ok = (str(has) in flat) == (op == "=")
            elif name == "tracker_id":
                ok = (str(issue["tracker"]["id"]) in flat) == (op == "=")
            else:
                raise AssertionError(f"fake Redmine: unknown filter {name}")
            if not ok:
                return False
        return True

    @app.get("/issues.json")
    async def list_issues(request: Request):
        q = request.query_params
        filters: dict[str, tuple[str, list[str]]] = {}
        for name in q.getlist("f[]"):
            filters[name] = (q[f"op[{name}]"], q.getlist(f"v[{name}][]"))
        assert "status_id" in filters, "the proxy must always send a status filter"
        found = [i for i in issues.values() if matches(i, filters)]
        sort = q.get("sort", "id")
        field, _, direction = sort.partition(":")
        keys = {"updated_on": "updated_on", "created_on": "created_on", "id": "id", "subject": "subject"}
        found.sort(key=lambda i: i[keys.get(field, "id")], reverse=direction == "desc")
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", 25))
        page = [{k: v for k, v in i.items() if k not in ("journals", "attachments")} for i in found[offset:offset + limit]]
        return {"issues": page, "total_count": len(found), "offset": offset, "limit": limit}

    @app.get("/issues/{iid}.json")
    async def get_issue(iid: int, include: str = ""):
        if iid not in issues:
            return JSONResponse({}, status_code=404)
        issue = dict(issues[iid])
        inc = include.split(",")
        if "journals" not in inc:
            issue.pop("journals")
        if "attachments" not in inc:
            issue.pop("attachments")
        if "allowed_statuses" in inc:
            issue["allowed_statuses"] = [s for s in statuses if s["id"] in (2, 3, 5)]
        return {"issue": issue}

    @app.put("/issues/{iid}.json")
    async def put_issue(iid: int, request: Request):
        data = (await request.json())["issue"]
        app.state.puts.append((iid, data))
        issue = issues[iid]
        if data.get("status_id") == 3 and issue["status"]["id"] == 5:
            return JSONResponse({"errors": ["Status is invalid"]}, status_code=422)
        if "status_id" in data:
            issue["status"] = next(s for s in statuses if s["id"] == data["status_id"])
        if "notes" in data:
            issue["journals"].append({"id": 100 + len(issue["journals"]), "user": users[1], "notes": data["notes"],
                                      "created_on": "2026-11-30T00:40:00Z"})
        if "subject" in data:
            issue["subject"] = data["subject"]
        if "assigned_to_id" in data:
            issue["assigned_to"] = users.get(data["assigned_to_id"]) if data["assigned_to_id"] != "" else None
        if "priority_id" in data:
            issue["priority"] = next(p for p in prios if p["id"] == data["priority_id"])
        return Response(status_code=204)

    @app.post("/issues.json")
    async def post_issue(request: Request):
        data = (await request.json())["issue"]
        i = app.state.next_id[0]
        app.state.next_id[0] += 1
        make(i, data["project_id"], data["subject"], 1, data.get("assigned_to_id") or None)
        return JSONResponse({"issue": issues[i]}, status_code=201)

    return app
