import pytest


def test_issue_has_fix_versions(proxy):
    v = proxy.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["fixVersions"]
    assert [x["name"] for x in v] == ["Release 1"]
    assert {"id", "name", "self", "archived"} <= v[0].keys()
    assert proxy.call("GET", "/rest/api/2/issue/PROJ-3").json()["fields"]["fixVersions"] == []


def test_field_list_has_fix_versions(proxy):
    assert "fixVersions" in {f["id"] for f in proxy.call("GET", "/rest/api/2/field").json()}


@pytest.mark.parametrize("jql,expected", [
    ('fixVersion = "Release 1"', {"PROJ-1", "PROJ-2"}),
    ("fixVersion > 1", None),
    ('fixVersion in ("Release 1", "Release 2")', {"PROJ-1", "PROJ-2", "DEMO-4"}),
    ('fixVersion != "Release 1"', {"PROJ-3", "DEMO-4", "DEMO-5"}),
    ('fixVersion not in ("Release 1")', {"PROJ-3", "DEMO-4", "DEMO-5"}),
    ("fixVersion is EMPTY", {"PROJ-3", "DEMO-5"}),
    ("fixVersion is not EMPTY", {"PROJ-1", "PROJ-2", "DEMO-4"}),
    ('fixVersion = "release 1" AND statusCategory != Done AND assignee = currentUser()', {"PROJ-1"}),
])
def test_fix_version_jql(proxy, jql, expected):
    if expected is None:
        assert proxy.search(jql).status_code == 400
    else:
        assert set(proxy.keys(jql)) == expected


def test_unknown_fix_version_is_400(proxy):
    r = proxy.search('fixVersion = "Nope"')
    assert r.status_code == 400 and "'fixVersion'" in r.json()["errorMessages"][0]


def test_project_versions_endpoint(proxy):
    r = proxy.call("GET", "/rest/api/2/project/10/versions").json()
    assert [v["name"] for v in r] == ["Release 1"]
    assert r[0]["releaseDate"] == "2026-12-31"
    assert proxy.call("GET", "/rest/api/2/project/PROJ/versions").json()[0]["name"] == "Release 1"
