"""Contract tests: replay the calls in docs/orca-jira-endpoints.md and check the response shapes
that the reference mock server returns (tools/mock_jira_server.py)."""

import pytest

SEARCH_FIELDS = ("summary,project,issuetype,status,assignee,reporter,priority,labels,created,updated,parent,"
                 "timeoriginalestimate,timeestimate,customfield_10020,customfield_10016")
ISSUE_KEYS = {"id", "key", "self", "fields"}
FIELD_KEYS = {"summary", "project", "issuetype", "status", "reporter", "priority", "labels", "created", "updated"}


def test_myself(proxy):
    body = proxy.call("GET", "/rest/api/2/myself").json()
    assert {"name", "key", "accountId", "displayName", "emailAddress", "active"} <= body.keys()
    assert body["displayName"] == "Test User"


def test_project(proxy):
    body = proxy.call("GET", "/rest/api/2/project").json()
    assert {p["key"] for p in body} == {"PROJ", "DEMO"}
    assert {"id", "key", "name", "projectTypeKey", "self"} <= body[0].keys()


def test_field_has_sprint_and_story_points(proxy):
    fields = {f["id"]: f for f in proxy.call("GET", "/rest/api/2/field").json()}
    assert fields["customfield_10020"]["name"] == "Sprint"
    assert fields["customfield_10016"]["schema"]["custom"].endswith("jsw-story-points")


def test_priority(proxy):
    assert [p["name"] for p in proxy.call("GET", "/rest/api/2/priority").json()] == ["Low", "Normal", "High"]


def test_search_body_shape(proxy):
    r = proxy.search("assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC",
                     fields=SEARCH_FIELDS.split(","))
    body = r.json()
    assert {"startAt", "maxResults", "total", "issues"} <= body.keys()
    for issue in body["issues"]:
        assert ISSUE_KEYS <= issue.keys()
        assert FIELD_KEYS <= issue["fields"].keys()
        assert issue["fields"]["status"]["statusCategory"]["key"] in ("new", "indeterminate", "done")


def test_issue_detail(proxy):
    r = proxy.call("GET", f"/rest/api/2/issue/PROJ-1?fields={SEARCH_FIELDS},description,attachment&expand=renderedFields")
    body = r.json()
    assert body["key"] == "PROJ-1"
    assert body["fields"]["description"] == "Description of Fix login redirect"
    assert body["fields"]["attachment"] == []
    assert "renderedFields" in body
    assert body["fields"]["timeoriginalestimate"] == 7200
    assert body["fields"]["timeestimate"] == 5400


def test_issue_fields_parameter_limits_output(proxy):
    body = proxy.call("GET", "/rest/api/2/issue/PROJ-1?fields=summary").json()
    assert set(body["fields"]) == {"summary"}


def test_issue_wrong_project_prefix_is_404(proxy):
    assert proxy.call("GET", "/rest/api/2/issue/DEMO-1").status_code == 404
    assert proxy.call("GET", "/rest/api/2/issue/NOPE-999").status_code == 404
    assert proxy.call("GET", "/rest/api/2/issue/garbage").status_code == 404


def test_comment_flow(proxy):
    path = "/rest/api/2/issue/PROJ-1/comment"
    empty = proxy.call("GET", f"{path}?orderBy=created&expand=renderedBody").json()
    assert empty["total"] == 0 and empty["comments"] == []
    added = proxy.call("POST", path, json={"body": "hello *world*"})
    assert added.status_code == 201
    assert added.json()["body"] == "hello *world*"
    listing = proxy.call("GET", f"{path}?orderBy=created&expand=renderedBody").json()
    assert listing["total"] == 1
    assert {"id", "author", "body", "created", "updated", "renderedBody"} <= listing["comments"][0].keys()
    assert proxy.call("POST", path, json={"body": "  "}).status_code == 400


def test_transitions_flow(proxy):
    path = "/rest/api/2/issue/PROJ-1/transitions"
    body = proxy.call("GET", f"{path}?expand=transitions.fields").json()
    by_name = {t["name"]: t for t in body["transitions"]}
    assert set(by_name) == {"In Progress", "Review", "Closed"}
    assert by_name["Closed"]["to"]["statusCategory"]["key"] == "done"
    assert by_name["Review"]["to"]["statusCategory"]["key"] == "indeterminate"
    r = proxy.call("POST", path, json={"transition": {"id": by_name["In Progress"]["id"]}})
    assert r.status_code == 204 and r.content == b""
    assert proxy.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["status"]["name"] == "In Progress"
    assert proxy.call("POST", path, json={"transition": {"id": "abc"}}).status_code == 400


def test_transition_refused_by_redmine_workflow_is_400(proxy):
    proxy.fake.state.issues[5]["project"]["id"] = 10
    r = proxy.call("POST", "/rest/api/2/issue/PROJ-5/transitions", json={"transition": {"id": "3"}})
    assert r.status_code == 400
    assert "Status is invalid" in r.json()["errorMessages"][0]


def test_createmeta(proxy):
    types = proxy.call("GET", "/rest/api/2/issue/createmeta/10/issuetypes").json()
    assert [t["name"] for t in types["issueTypes"]] == ["Bug", "Feature"]
    meta = proxy.call("GET", "/rest/api/2/issue/createmeta/10/issuetypes/1").json()
    assert {f["fieldId"] for f in meta["fields"]} >= {"summary", "description", "priority"}


def test_agile_and_filters_are_empty(proxy):
    board = proxy.call("GET", "/rest/agile/1.0/board?projectKeyOrId=PROJ&maxResults=2").json()
    assert board["values"] == [] and board["total"] == 0
    assert proxy.call("GET", "/rest/api/2/filter/favourite?expand=jql").json() == []
    assert proxy.call("GET", "/rest/api/2/filter/123").status_code == 404


def test_assignable_users(proxy):
    r = proxy.call("GET", "/rest/api/2/user/assignable/search?issueKey=PROJ-1&maxResults=50")
    assert [u["displayName"] for u in r.json()] == ["Test User", "Anna Example"]
    assert {"name", "key", "accountId", "displayName", "active"} <= r.json()[0].keys()


@pytest.mark.parametrize("jql,expected", [
    ("assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC", {"PROJ-1", "DEMO-4"}),
    ("reporter = currentUser() AND statusCategory != Done ORDER BY updated DESC", {"PROJ-1", "PROJ-2", "PROJ-3", "DEMO-4"}),
    ("statusCategory != Done ORDER BY updated DESC", {"PROJ-1", "PROJ-2", "PROJ-3", "DEMO-4"}),
    ("assignee = currentUser() AND statusCategory = Done ORDER BY updated DESC", {"DEMO-5"}),
    ('text ~ "test*"', set()),
    ('text ~ "export*"', {"PROJ-2"}),
    ('text ~ \\"export*\\"', {"PROJ-2"}),
    ("key = PROJ-1", {"PROJ-1"}),
    ('statusCategory != Done AND status in ("In Progress", "New") ORDER BY updated DESC', {"PROJ-1", "PROJ-2", "DEMO-4"}),
    ("project = DEMO", {"DEMO-4", "DEMO-5"}),
    ("", {"PROJ-1", "PROJ-2", "PROJ-3", "DEMO-4", "DEMO-5"}),
])
def test_jql_patterns(proxy, jql, expected):
    assert set(proxy.keys(jql)) == expected


def test_search_paging(proxy):
    body = proxy.search("ORDER BY key ASC", startAt=1, maxResults=2).json()
    assert body["total"] == 5 and body["startAt"] == 1
    assert [i["key"] for i in body["issues"]] == ["PROJ-2", "PROJ-3"]
