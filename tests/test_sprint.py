import pytest


def test_issue_sprint_field(proxy):
    sprints = proxy.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["customfield_10020"]
    assert len(sprints) == 1
    s = sprints[0]
    assert s["id"] == 1 and s["name"] == "Release 1" and s["state"] == "active" and s["boardId"] == 10
    assert s["endDate"] == "2026-12-31T00:00:00.000Z"
    closed = proxy.call("GET", "/rest/api/2/issue/DEMO-4").json()["fields"]["customfield_10020"][0]
    assert closed["state"] == "closed"
    assert proxy.call("GET", "/rest/api/2/issue/PROJ-3").json()["fields"]["customfield_10020"] is None


def test_sprint_field_in_search(proxy):
    issues = {i["key"]: i for i in proxy.search("ORDER BY key ASC").json()["issues"]}
    assert issues["PROJ-2"]["fields"]["customfield_10020"][0]["state"] == "active"
    assert issues["DEMO-4"]["fields"]["customfield_10020"][0]["state"] == "closed"


@pytest.mark.parametrize("jql,expected", [
    ("sprint in openSprints()", {"PROJ-1", "PROJ-2"}),
    ("statusCategory != Done AND sprint in openSprints() ORDER BY updated DESC", {"PROJ-1", "PROJ-2"}),
    ("sprint in closedSprints()", {"DEMO-4"}),
    ("sprint not in openSprints()", {"PROJ-3", "DEMO-4", "DEMO-5"}),
    ("sprint in futureSprints()", set()),
    ('sprint = "Release 1"', {"PROJ-1", "PROJ-2"}),
    ("sprint = 2", {"DEMO-4"}),
    ("sprint is EMPTY", {"PROJ-3", "DEMO-5"}),
    ("sprint is not EMPTY", {"PROJ-1", "PROJ-2", "DEMO-4"}),
])
def test_sprint_jql(proxy, jql, expected):
    assert set(proxy.keys(jql)) == expected


def test_unknown_sprint_and_function(proxy):
    assert proxy.search('sprint = "Nope"').status_code == 400
    assert proxy.search("sprint in somethingElse()").status_code == 400


def test_sprint_and_fix_version_cannot_be_combined(proxy):
    assert proxy.search('sprint in openSprints() AND fixVersion = "Release 1"').status_code == 400


def test_agile_sprint_get(proxy):
    s = proxy.call("GET", "/rest/agile/1.0/sprint/1").json()
    assert s["name"] == "Release 1" and s["state"] == "active"
    assert proxy.call("GET", "/rest/agile/1.0/sprint/99").status_code == 404


def test_switch_off_disables_sprint(make_proxy):
    p = make_proxy(sprint_from_versions=False)
    assert p.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["customfield_10020"] is None
    assert p.call("GET", "/rest/agile/1.0/sprint/1").status_code == 404


def test_project_that_hides_versions_does_not_break_search(proxy):
    proxy.fake.state.projects.append({"id": 14, "identifier": "hidden", "name": "Hidden"})
    assert set(proxy.keys("sprint in openSprints()")) == {"PROJ-1", "PROJ-2"}
    assert set(proxy.keys('fixVersion = "Release 1"')) == {"PROJ-1", "PROJ-2"}
    assert proxy.call("GET", "/rest/api/2/project/PROJ/versions").status_code == 200
