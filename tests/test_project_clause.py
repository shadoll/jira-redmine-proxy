import itertools

import pytest

PROJECTS = [
    {"id": 20, "identifier": "ai", "name": "AI"},
    {"id": 21, "identifier": "13chats-app", "name": "13 Chats App"},
    {"id": 10026, "identifier": "dev", "name": "Development"},
]
FORMS = [
    'project = AI', 'project = "AI"', "project = 'AI'", 'project = ai',
    "project = '13CHATS-APP'", 'project = 13CHATS-APP', 'project = "13CHATS-APP"', 'project = "13chats-app"',
    'project in ("AI", "13CHATS-APP")', "project in (AI, 13CHATS-APP)", 'project = 20', 'project = "20"',
    'project = 10026', 'project = "10026"', 'project = "13 Chats App"', 'project = "Development"',
    'project=AI', 'project  =  "AI"', 'PROJECT = AI', 'project = \\"AI\\"',
]
SUFFIXES = [
    '', ' ORDER BY updated DESC',
    ' AND assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC',
    ' AND reporter = currentUser() AND statusCategory != Done ORDER BY updated DESC',
    ' AND statusCategory != Done AND status in ("New") ORDER BY updated DESC',
    ' AND text ~ "x*"',
]
MODES = ["id", "prefix", "project"]


@pytest.mark.parametrize("mode,form,suffix", list(itertools.product(MODES, FORMS, SUFFIXES)))
def test_project_forms_are_accepted(make_proxy, mode, form, suffix):
    p = make_proxy(key_mode=mode)
    p.fake.state.projects.extend(PROJECTS)
    r = p.search(form + suffix)
    assert r.status_code == 200, (form + suffix, r.text)


def test_project_filter_selects_issues(make_proxy):
    p = make_proxy(key_mode="id")
    state = p.fake.state
    state.projects.extend(PROJECTS)
    state.make(900, 20, "In AI", 1, 1)
    state.make(901, 21, "In chats", 1, 1)
    assert p.keys('project = "AI" ORDER BY updated DESC') == ["900"]
    assert p.keys("project = 13CHATS-APP") == ["901"]
    assert p.keys("project = 21") == ["901"]
    assert p.keys('project = "13 Chats App"') == ["901"]
    assert sorted(p.keys("project in (AI, 13chats-app)")) == ["900", "901"]


def test_project_name_ambiguous_is_rejected(make_proxy):
    p = make_proxy()
    p.fake.state.projects.extend([{"id": 30, "identifier": "a1", "name": "Same"}, {"id": 31, "identifier": "a2", "name": "same"}])
    r = p.search('project = "Same"')
    assert r.status_code == 400
    assert "more than one" in r.json()["errorMessages"][0]


def test_unknown_project_error_is_jira_style(make_proxy):
    r = make_proxy().search("project = NOPE")
    assert r.status_code == 400
    assert r.json()["errorMessages"] == ["The value 'NOPE' does not exist for the field 'project'."]


def test_jql_error_is_jira_style_with_reason(make_proxy):
    body = make_proxy().search("foo = 1").json()
    assert body["errorMessages"] == ["Error in the JQL query: JQL field 'foo' is not supported by this proxy."]
    assert body["errors"] == {"jql": "JQL field 'foo' is not supported by this proxy."}


def test_refused_search_logs_jql_and_error_but_no_key(make_proxy, caplog):
    from fake_redmine import API_KEY
    p = make_proxy()
    with caplog.at_level("WARNING", logger="jira_redmine_proxy"):
        assert p.search('project = NOPE AND text ~ "x"').status_code == 400
        assert p.search("foo = 1").status_code == 400
    lines = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("project = NOPE" in m and "does not exist for the field 'project'" in m for m in lines)
    assert any("foo = 1" in m for m in lines)
    assert API_KEY not in caplog.text and "Bearer" not in caplog.text


def test_non_string_jql_is_400(make_proxy):
    r = make_proxy().call("POST", "/rest/api/2/search", json={"jql": ["a"]})
    assert r.status_code == 400
