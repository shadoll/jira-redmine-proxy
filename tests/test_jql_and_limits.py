import pytest

from jira_redmine_proxy.errors import UnsupportedJql
from jira_redmine_proxy.jql import parse_jql


@pytest.mark.parametrize("jql", [
    "labels = bug",
    "assignee = currentUser() OR reporter = currentUser()",
    "(assignee = currentUser() OR reporter = currentUser())",
    "created >= -7d",
    "assignee = someone.else",
    "status = Nonexistent",
    "statusCategory = Weird",
    "project = NOPE",
    'text ~ "a" AND summary ~ "b"',
    "assignee = currentUser() ORDER BY nonsense",
    "assignee =",
    "foo",
])
def test_unsupported_jql_gives_clear_400(proxy, jql):
    r = proxy.search(jql)
    assert r.status_code == 400, r.text
    assert r.json()["errorMessages"], "must carry a message"


def test_sprint_error_names_the_field_when_switch_is_off(make_proxy):
    r = make_proxy(sprint_from_versions=False).search("sprint in openSprints()")
    assert r.status_code == 400 and "'sprint'" in r.json()["errorMessages"][0]


def test_parser_order_and_values():
    q = parse_jql('assignee in (a, "b c") AND key != X-1 ORDER BY updated DESC, key')
    assert [c.op for c in q.clauses] == ["in", "!="]
    assert [v.text for v in q.clauses[0].values] == ["a", "b c"]
    assert q.order == [("updated", True), ("key", False)]


def test_parser_rejects_or():
    with pytest.raises(UnsupportedJql):
        parse_jql("a = 1 OR b = 2")


def test_assignee_empty_and_not_equal(proxy):
    assert set(proxy.keys("assignee is EMPTY")) == {"PROJ-3"}
    assert set(proxy.keys("assignee != currentUser() AND statusCategory != Done")) == {"PROJ-2", "PROJ-3"}


def test_priority_and_type_filters(proxy):
    assert set(proxy.keys("priority = High")) == {"PROJ-1"}
    assert set(proxy.keys("issuetype = Feature")) == {"PROJ-2"}


def test_status_conflict_gives_empty_result(proxy):
    assert proxy.keys("statusCategory = Done AND status = New") == []


def test_config_status_category_table_is_used(make_proxy):
    p = make_proxy(status_categories={}, default_status_category="new")
    status = p.call("GET", "/rest/api/2/issue/PROJ-2").json()["fields"]["status"]
    assert status["statusCategory"]["key"] == "new"
    assert p.call("GET", "/rest/api/2/issue/DEMO-5").json()["fields"]["status"]["statusCategory"]["key"] == "done"


# --- write limits ---------------------------------------------------------------------------

def _forbidden(r, switch):
    assert r.status_code == 403, r.text
    body = r.json()
    assert switch in body["errorMessages"][0]
    assert "errors" in body


@pytest.mark.parametrize("fields,switch", [
    ({"summary": "new"}, "ALLOW_TITLE_CHANGE"),
    ({"priority": {"id": "3"}}, "ALLOW_PRIORITY_CHANGE"),
    ({"labels": ["x"]}, "ALLOW_LABEL_CHANGE"),
    ({"assignee": {"name": "2"}}, "ALLOW_ASSIGNEE_CHANGE"),
])
def test_disabled_field_changes_return_403(proxy, fields, switch):
    _forbidden(proxy.call("PUT", "/rest/api/2/issue/PROJ-1", json={"fields": fields}), switch)
    assert proxy.fake.state.puts == []


def test_label_update_operation_is_403(proxy):
    _forbidden(proxy.call("PUT", "/rest/api/2/issue/PROJ-1", json={"update": {"labels": [{"add": "x"}]}}), "ALLOW_LABEL_CHANGE")


def test_disabled_assignee_put_and_create(proxy):
    _forbidden(proxy.call("PUT", "/rest/api/2/issue/PROJ-1/assignee", json={"name": "2"}), "ALLOW_ASSIGNEE_CHANGE")
    r = proxy.call("POST", "/rest/api/2/issue", json={"fields": {"project": {"id": "10"}, "issuetype": {"id": "1"}, "summary": "s"}})
    _forbidden(r, "ALLOW_CREATE")
    assert proxy.fake.state.puts == [] and len(proxy.fake.state.issues) == 5


def test_mixed_change_is_all_or_nothing(make_proxy):
    p = make_proxy(allow_priority_change=True)
    r = p.call("PUT", "/rest/api/2/issue/PROJ-1", json={"fields": {"priority": {"id": "1"}, "summary": "x"}})
    assert r.status_code == 403
    assert p.fake.state.puts == []


def test_enabled_changes_work(make_proxy):
    p = make_proxy(allow_create=True, allow_assignee_change=True, allow_priority_change=True, allow_title_change=True)
    assert p.call("PUT", "/rest/api/2/issue/PROJ-1", json={"fields": {"summary": "renamed", "priority": {"id": "1"}}}).status_code == 204
    issue = p.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]
    assert issue["summary"] == "renamed" and issue["priority"]["name"] == "Low"
    assert p.call("PUT", "/rest/api/2/issue/PROJ-1/assignee", json={"name": "2"}).status_code == 204
    assert p.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["assignee"]["displayName"] == "Anna Example"
    assert p.call("PUT", "/rest/api/2/issue/PROJ-1/assignee", json={"name": None}).status_code == 204
    assert p.call("GET", "/rest/api/2/issue/PROJ-1").json()["fields"]["assignee"] is None
    created = p.call("POST", "/rest/api/2/issue", json={"fields": {
        "project": {"id": "10"}, "issuetype": {"id": "1"}, "summary": "brand new", "description": "d"}})
    assert created.status_code == 201
    assert created.json()["key"] == "PROJ-6"
    assert p.call("PUT", "/rest/api/2/issue/PROJ-1/assignee", json={"name": "not-a-number"}).status_code == 400


def test_enabled_label_change_is_still_unsupported(make_proxy):
    p = make_proxy(allow_label_change=True)
    assert p.call("PUT", "/rest/api/2/issue/PROJ-1", json={"fields": {"labels": ["x"]}}).status_code == 400
