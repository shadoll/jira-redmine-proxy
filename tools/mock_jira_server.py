import json, sys, datetime, re, copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = sys.argv[1]
PORT = int(sys.argv[2])
B = f"http://127.0.0.1:{PORT}"

def mkuser(n, name, mail):
    return {"self": f"{B}/rest/api/2/user?username={n}", "name": n, "key": n, "accountId": n,
            "displayName": name, "emailAddress": mail, "active": True, "avatarUrls": {"48x48": ""}}
USERS = [mkuser("test", "Test User", "test@example.com"), mkuser("anna", "Anna Kovalenko", "anna@example.com"),
         mkuser("ivan", "Ivan Petrenko", "ivan@example.com"), mkuser("olga", "Olga Shevchenko", "olga@example.com"),
         mkuser("max", "Max Bondar", "max@example.com")]
ME = USERS[0]
INFO = {"baseUrl": B, "version": "9.12.0", "versionNumbers": [9, 12, 0], "deploymentType": "Server",
        "buildNumber": 912000, "serverTitle": "Mock"}
PROJECTS = [
    {"id": "10000", "key": "TEST", "name": "Test Project", "projectTypeKey": "software", "self": f"{B}/rest/api/2/project/10000"},
    {"id": "10001", "key": "DEMO", "name": "Demo Project", "projectTypeKey": "software", "self": f"{B}/rest/api/2/project/10001"},
]
FIELDS = [
    {"id": "summary", "name": "Summary", "custom": False, "schema": {"type": "string", "system": "summary"}},
    {"id": "status", "name": "Status", "custom": False, "schema": {"type": "status", "system": "status"}},
    {"id": "assignee", "name": "Assignee", "custom": False, "schema": {"type": "user", "system": "assignee"}},
    {"id": "labels", "name": "Labels", "custom": False, "schema": {"type": "array", "items": "string", "system": "labels"}},
    {"id": "customfield_10020", "name": "Sprint", "custom": True, "schema": {"type": "array", "items": "json", "custom": "com.pyxis.greenhopper.jira:gh-sprint"}},
    {"id": "customfield_10016", "name": "Story point estimate", "custom": True, "schema": {"type": "number", "custom": "com.pyxis.greenhopper.jira:jsw-story-points"}},
]
CATS = {"new": {"id": 2, "key": "new", "name": "To Do"}, "indeterminate": {"id": 4, "key": "indeterminate", "name": "In Progress"},
        "done": {"id": 3, "key": "done", "name": "Done"}}
STATUSES = [{"id": "1", "name": "To Do", "statusCategory": CATS["new"]},
            {"id": "2", "name": "In Progress", "statusCategory": CATS["indeterminate"]},
            {"id": "4", "name": "In Review", "statusCategory": CATS["indeterminate"]},
            {"id": "3", "name": "Done", "statusCategory": CATS["done"]}]
PRIOS = [{"id": "1", "name": "Highest"}, {"id": "2", "name": "High"}, {"id": "3", "name": "Medium"},
         {"id": "4", "name": "Low"}, {"id": "5", "name": "Lowest"}]
ITYPES = [{"id": "10001", "name": "Task", "subtask": False}, {"id": "10002", "name": "Bug", "subtask": False},
          {"id": "10003", "name": "Story", "subtask": False}]

def mk_issue(i, proj, summ, st, pr, asg, labels, itype):
    return {"id": str(10000 + i), "key": f"{proj['key']}-{i}", "self": f"{B}/rest/api/2/issue/{10000+i}",
            "fields": {"summary": summ, "project": proj, "issuetype": itype, "status": st, "assignee": asg, "reporter": ME,
                       "priority": pr, "labels": labels, "created": "2026-11-01T10:00:00.000+0000",
                       "updated": "2026-11-29T10:00:00.000+0000", "description": f"Description of *{summ}*",
                       "attachment": [], "timeoriginalestimate": 7200, "timeestimate": 3600}, "_comments": []}
ISSUES = {}
for k, args in enumerate([
    (1, PROJECTS[0], "Fix login redirect", STATUSES[0], PRIOS[1], ME, ["backend", "bug"], ITYPES[1]),
    (2, PROJECTS[0], "Add export to CSV", STATUSES[1], PRIOS[2], USERS[1], ["feature"], ITYPES[2]),
    (3, PROJECTS[0], "Update docs", STATUSES[2], PRIOS[3], None, [], ITYPES[0]),
    (4, PROJECTS[1], "Refactor cache layer", STATUSES[1], PRIOS[0], ME, ["tech-debt"], ITYPES[0]),
    (5, PROJECTS[1], "Old task already done", STATUSES[3], PRIOS[4], ME, [], ITYPES[0]),
    (6, PROJECTS[1], "Reported by me, assigned to Ivan", STATUSES[0], PRIOS[2], USERS[2], ["ui"], ITYPES[2]),
]):
    ISSUES[f"{args[1]['key']}-{args[0]}"] = mk_issue(*args)
NEXT = [7]

def public(iss):
    return {k: v for k, v in iss.items() if not k.startswith("_")}

def find_issue(key): return ISSUES.get(key)

def do_search(body):
    jql = (json.loads(body or "{}").get("jql") or "")
    res = list(ISSUES.values())
    if re.search(r"statusCategory\s*!=\s*Done", jql): res = [i for i in res if i["fields"]["status"]["statusCategory"]["key"] != "done"]
    elif re.search(r"statusCategory\s*=\s*Done", jql): res = [i for i in res if i["fields"]["status"]["statusCategory"]["key"] == "done"]
    if re.search(r"assignee\s*=\s*currentUser", jql): res = [i for i in res if i["fields"]["assignee"] and i["fields"]["assignee"]["name"] == "test"]
    m = re.search(r"key\s*=\s*([A-Z]+-\d+)", jql)
    if m: res = [i for i in res if i["key"] == m.group(1)]
    m = re.search(r'text\s*~\s*\\?"([^"\\*]*)', jql)
    if m: res = [i for i in res if m.group(1).lower() in i["fields"]["summary"].lower()]
    return {"startAt": 0, "maxResults": 50, "total": len(res), "issues": [public(i) for i in res]}

def apply_fields(iss, fields, update):
    f = iss["fields"]
    if "summary" in fields: f["summary"] = fields["summary"]
    if "description" in fields: f["description"] = fields["description"]
    if "labels" in fields: f["labels"] = fields["labels"]
    if "priority" in fields:
        p = fields["priority"]
        f["priority"] = next((x for x in PRIOS if p and (x["id"] == str(p.get("id")) or x["name"] == p.get("name"))), None)
    if "assignee" in fields: f["assignee"] = set_assignee(fields["assignee"])
    for op in (update or {}).get("labels", []):
        if "add" in op and op["add"] not in f["labels"]: f["labels"].append(op["add"])
        if "remove" in op and op["remove"] in f["labels"]: f["labels"].remove(op["remove"])
        if "set" in op: f["labels"] = [x.get("name", x) if isinstance(x, dict) else x for x in op["set"]]
    f["updated"] = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S.000+0000")

def set_assignee(a):
    if not a: return None
    key = a.get("name") or a.get("accountId") or a.get("key")
    return next((u for u in USERS if u["name"] == key), None)

def route(m, p, q, body):
    j = json.loads(body) if body and body.strip().startswith("{") else {}
    if p.endswith("/myself"): return 200, ME
    if p.endswith("/serverInfo"): return 200, INFO
    if p.endswith("/rest/api/2/project"): return 200, PROJECTS
    if p.endswith("/rest/api/2/field"): return 200, FIELDS
    if p.endswith("/rest/api/2/priority"): return 200, PRIOS
    if p.endswith("/rest/api/2/status"): return 200, STATUSES
    if p.endswith("/rest/api/2/search"): return 200, do_search(body)
    mm = re.search(r"/rest/api/2/issue/([A-Z]+-\d+)/transitions$", p)
    if mm:
        iss = find_issue(mm.group(1))
        if not iss: return 404, {"errorMessages": ["no issue"]}
        if m == "GET":
            return 200, {"transitions": [{"id": f"2{s['id']}", "name": s["name"], "to": s} for s in STATUSES if s["id"] != iss["fields"]["status"]["id"]]}
        tid = str(j.get("transition", {}).get("id", ""))
        st = next((s for s in STATUSES if f"2{s['id']}" == tid), None)
        if st: iss["fields"]["status"] = st
        return 204, None
    mm = re.search(r"/rest/api/2/issue/([A-Z]+-\d+)/comment$", p)
    if mm:
        iss = find_issue(mm.group(1))
        if not iss: return 404, {"errorMessages": ["no issue"]}
        if m == "GET":
            return 200, {"startAt": 0, "maxResults": 100, "total": len(iss["_comments"]), "comments": iss["_comments"]}
        c = {"id": str(20000 + len(iss["_comments"])), "author": ME, "body": j.get("body", ""),
             "created": "2026-11-30T00:40:00.000+0000", "updated": "2026-11-30T00:40:00.000+0000"}
        iss["_comments"].append(c)
        return 201, c
    mm = re.search(r"/rest/api/2/issue/([A-Z]+-\d+)/assignee$", p)
    if mm and m == "PUT":
        iss = find_issue(mm.group(1))
        if iss: iss["fields"]["assignee"] = set_assignee(j if j else None)
        return 204, None
    mm = re.search(r"/rest/api/2/issue/([A-Z]+-\d+)$", p)
    if mm:
        iss = find_issue(mm.group(1))
        if not iss: return 404, {"errorMessages": ["Issue does not exist"], "errors": {}}
        if m == "GET": return 200, public(iss)
        if m == "PUT":
            apply_fields(iss, j.get("fields", {}), j.get("update")); return 204, None
    if re.search(r"/rest/api/2/user/assignable", p) or re.search(r"/rest/api/2/user/search", p):
        qs = dict(x.split("=", 1) for x in q.split("&") if "=" in x)
        term = (qs.get("query") or qs.get("username") or "").lower()
        return 200, [u for u in USERS if term in u["displayName"].lower() or term in u["name"]]
    mm = re.search(r"/issue/createmeta/([^/]+)/issuetypes/([^/]+)$", p)
    if mm:
        return 200, {"startAt": 0, "maxResults": 100, "total": 3, "isLast": True, "fields": [
            {"fieldId": "summary", "name": "Summary", "required": True, "schema": {"type": "string", "system": "summary"}, "operations": ["set"]},
            {"fieldId": "description", "name": "Description", "required": False, "schema": {"type": "string", "system": "description"}, "operations": ["set"]},
            {"fieldId": "priority", "name": "Priority", "required": False, "schema": {"type": "priority", "system": "priority"}, "operations": ["set"], "allowedValues": PRIOS},
            {"fieldId": "labels", "name": "Labels", "required": False, "schema": {"type": "array", "items": "string", "system": "labels"}, "operations": ["add", "set", "remove"]}]}
    if re.search(r"/issue/createmeta/([^/]+)/issuetypes$", p):
        return 200, {"startAt": 0, "maxResults": 100, "total": 3, "isLast": True, "issueTypes": ITYPES}
    if "/rest/api/2/issue/createmeta" in p: return 200, {"projects": []}
    if m == "POST" and p.endswith("/rest/api/2/issue"):
        f = j.get("fields", {})
        proj = next((x for x in PROJECTS if x["id"] == str(f.get("project", {}).get("id")) or x["key"] == f.get("project", {}).get("key")), PROJECTS[0])
        it = next((x for x in ITYPES if x["id"] == str(f.get("issuetype", {}).get("id"))), ITYPES[0])
        n = NEXT[0]; NEXT[0] += 1
        iss = mk_issue(n, proj, f.get("summary", ""), STATUSES[0], PRIOS[2], ME, f.get("labels", []), it)
        iss["key"] = f"{proj['key']}-{n}"; iss["fields"]["description"] = f.get("description", "")
        ISSUES[iss["key"]] = iss
        return 201, {"id": iss["id"], "key": iss["key"], "self": iss["self"]}
    if re.search(r"/rest/api/2/filter/favourite", p): return 200, []
    if "/rest/agile/1.0/board" in p and p.endswith("/board"):
        return 200, {"maxResults": 50, "startAt": 0, "total": 0, "isLast": True, "values": []}
    return 404, {"errorMessages": ["mock: not implemented"], "errors": {}}


class H(BaseHTTPRequestHandler):
    def _do(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        auth = self.headers.get("Authorization", "")
        p, _, q = self.path.partition("?")
        try:
            code, out = route(self.command, p, q, body)
        except Exception as e:
            code, out = 500, {"errorMessages": [f"mock error: {e}"]}
        rec = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "m": self.command, "path": self.path,
               "auth_scheme": auth.split(" ")[0] if auth else "none", "status": code, "body": body[:1500]}
        with open(LOG, "a") as f: f.write(json.dumps(rec) + "\n")
        data = b"" if out is None else json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    do_GET = do_POST = do_PUT = do_DELETE = _do
    def log_message(self, *a): pass

ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
