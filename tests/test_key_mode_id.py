import pytest

from helpers import HOST
from jira_redmine_proxy.config import Settings
from jira_redmine_proxy.mapping import parse_key


@pytest.fixture
def idp(make_proxy):
    p = make_proxy(key_mode="id", key_prefix="IGNORED")
    state = p.fake.state
    state.projects.append({"id": 12, "identifier": "web-app", "name": "Web App"})
    state.make(48213, 12, "Issue 48213 in hyphenated project", 1, 1)
    return p


def test_config_accepts_id_and_ignores_prefix():
    assert Settings.from_env({"KEY_MODE": "id"}).key_mode == "id"
    assert Settings.from_env({"KEY_MODE": "id", "KEY_PREFIX": "RM"}).key_mode == "id"
    with pytest.raises(ValueError):
        Settings.from_env({"KEY_MODE": "number"})


@pytest.mark.parametrize("key,expected", [("48213", ("", 48213)), ("RM-5", ("rm", 5)), ("a-b-c-5", ("a-b-c", 5))])
def test_parse_key_bare_number(key, expected):
    assert parse_key(key) == expected


def test_key_is_the_bare_id_in_every_response(idp):
    body = idp.call("GET", "/rest/api/2/issue/48213").json()
    assert body["key"] == "48213" and body["id"] == "48213"
    assert body["fields"]["project"]["key"] == "WEB-APP"  # project key is not changed
    assert [i["key"] for i in idp.search("project = WEB-APP").json()["issues"]] == ["48213"]
    assert set(idp.keys("")) == {"1", "2", "3", "4", "5", "48213"}


@pytest.mark.parametrize("key", ["48213", "RM-48213", "WEB-APP-48213", "OTHER-48213"])
def test_all_old_and_new_forms_are_accepted(idp, key):
    r = idp.call("GET", f"/rest/api/2/issue/{key}")
    assert r.status_code == 200 and r.json()["key"] == "48213"


@pytest.mark.parametrize("jql", ["key = 48213", "issue = 48213", "id = 48213", "issuekey = 48213", "key = RM-48213",
                                 "key = WEB-APP-48213", "key in (48213)", "key in (RM-48213, 99999999)"])
def test_search_key_clauses(idp, jql):
    assert idp.keys(jql) == ["48213"]


def test_search_key_in_and_not_equal(idp):
    assert set(idp.keys("key in (1, RM-2, PROJ-3)")) == {"1", "2", "3"}
    assert set(idp.keys("key != 1 AND project = PROJ")) == {"2", "3"}


def test_text_search_with_number_stays_a_title_search(idp):
    assert idp.keys("text ~ 48213") == ["48213"]  # the title contains the number
    assert idp.keys("text ~ 8213") == ["48213"]  # a part of a number is not a key; it is a title match
    assert idp.keys('summary ~ "99999"') == []


def test_routes_with_bare_key(make_proxy):
    p = make_proxy(key_mode="id", allow_assignee_change=True, allow_title_change=True)
    assert p.call("POST", "/rest/api/2/issue/1/comment", json={"body": "hi"}).status_code == 201
    assert p.call("GET", "/rest/api/2/issue/1/comment").json()["total"] == 1
    assert p.call("GET", "/rest/api/2/issue/1/transitions").status_code == 200
    assert p.call("POST", "/rest/api/2/issue/1/transitions", json={"transition": {"id": "2"}}).status_code == 204
    assert p.call("PUT", "/rest/api/2/issue/1/assignee", json={"name": "2"}).status_code == 204
    assert p.call("PUT", "/rest/api/2/issue/1", json={"fields": {"summary": "x"}}).status_code == 204
    assert p.call("GET", "/rest/api/2/user/assignable/search?issueKey=1").status_code == 200
    assert p.call("GET", "/rest/api/2/issue/99999").status_code == 404
    assert p.call("GET", "/rest/api/2/issue/abc").status_code == 404


def test_create_response_and_parent(make_proxy):
    p = make_proxy(key_mode="id", allow_create=True)
    r = p.call("POST", "/rest/api/2/issue", json={"fields": {"project": {"key": "PROJ"}, "issuetype": {"id": "1"}, "summary": "s"}})
    assert r.status_code == 201 and r.json()["key"] == "6" and r.json()["id"] == "6"
    p.fake.state.issues[2]["parent"] = {"id": 1}
    assert p.call("GET", "/rest/api/2/issue/2").json()["fields"]["parent"]["key"] == "1"


@pytest.mark.parametrize("mode", ["project", "prefix", "id"])
@pytest.mark.parametrize("key", ["48213", "RM-48213", "WEB-APP-48213"])
def test_browse_in_all_modes(make_proxy, mode, key):
    r = make_proxy(key_mode=mode).client.get(f"/https://{HOST}/browse/{key}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"https://{HOST}/issues/48213"


@pytest.mark.parametrize("mode,first,old", [("project", "PROJ-1", "RM-1"), ("prefix", "RM-1", "PROJ-1"), ("id", "1", "RM-1")])
def test_three_modes_key_format(make_proxy, mode, first, old):
    p = make_proxy(key_mode=mode)
    assert p.call("GET", "/rest/api/2/issue/1").status_code == 200  # a bare number works in all modes
    assert p.keys("key = 1") == [first]
    assert p.call("GET", f"/rest/api/2/issue/{first}").json()["key"] == first
    if mode != "project":
        assert p.call("GET", f"/rest/api/2/issue/{old}").json()["key"] == first
    else:
        assert p.call("GET", f"/rest/api/2/issue/{old}").status_code == 404  # wrong prefix is strict in project mode
