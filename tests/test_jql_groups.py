import pathlib
import re

import pytest

from jira_redmine_proxy.errors import UnsupportedJql
from jira_redmine_proxy.jql import parse_jql, render

DOC = pathlib.Path(__file__).parent.parent / "docs" / "orca-jira-endpoints.md"
MODES = ["id", "prefix", "project"]


def doc_patterns() -> list[str]:
    section = DOC.read_text().split("## JQL patterns observed")[1].split("##")[0]
    out = []
    for line in section.splitlines():
        m = re.match(r"- `(.+?)`( \(.*\))?$", line)
        if m:
            out.append(m.group(1))
    return out


def split_order(jql: str) -> tuple[str, str]:
    body, sep, order = jql.partition(" ORDER BY ")
    return body, (sep + order) if sep else ""


def flat(jql: str) -> list[str]:
    return [render(c) for c in parse_jql(jql).clauses]


def test_doc_has_patterns():
    assert len(doc_patterns()) >= 8


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("pid", ['"116"', "116", '"92"'])
def test_exact_orca_project_lines(make_proxy, mode, pid):
    p = make_proxy(key_mode=mode)
    p.fake.state.projects.extend([{"id": 116, "identifier": "chats", "name": "Chats"},
                                  {"id": 92, "identifier": "ai", "name": "AI"}])
    p.fake.state.make(800, 116, "In 116", 1, 1)
    p.fake.state.make(801, 116, "Not mine", 1, 2)
    p.fake.state.make(802, 92, "In 92", 1, 1)
    jql = f"project = {pid} AND (assignee = currentUser() AND statusCategory != Done) ORDER BY updated DESC"
    keys = p.keys(jql)
    expected = {"116": 800, "92": 802}[pid.strip('"')]
    assert [k.split("-")[-1] for k in keys] == [str(expected)]


@pytest.mark.parametrize("pattern", doc_patterns())
def test_doc_patterns_alone_and_wrapped(make_proxy, pattern):
    p = make_proxy()
    p.fake.state.projects.append({"id": 116, "identifier": "chats", "name": "Chats"})
    p.fake.state.statuses.append({"id": 9, "name": "To Do", "is_closed": False})
    body, order = split_order(pattern)
    forms = [
        pattern,
        f"({body}){order}",
        f'project = "116" AND ({body}){order}',
        f'project = "116" AND {body}{order}',
    ]
    for jql in forms:
        r = p.search(jql)
        assert r.status_code == 200, (jql, r.text)


def test_flatten_forms():
    assert flat("(a = 1)") == ["a = 1"]
    assert flat("((a = 1 AND b = 2) AND c = 3)") == ["a = 1", "b = 2", "c = 3"]
    assert flat("(a = 1 AND (b = 2 AND (c = 3)))") == ["a = 1", "b = 2", "c = 3"]
    assert flat("a = 1 AND (b in (1, 2) AND c not in (3))") == ["a = 1", "b in (1, 2)", "c not in (3)"]
    assert parse_jql("(a = 1) ORDER BY updated DESC").order == [("updated", True)]
    assert parse_jql("(a = 1 AND b = 2) ORDER BY updated DESC, key").order == [("updated", True), ("key", False)]


def test_parentheses_in_quotes_are_text():
    q = parse_jql('text ~ "a (b" AND summary ~ ")x" ')
    assert [c.values[0].text for c in q.clauses] == ["a (b", ")x"]
    assert flat('(text ~ "fix (urgent)")') == ['text ~ "fix (urgent)"']


def test_or_same_field_becomes_in():
    assert flat('(status = "A" OR status = "B")') == ['status in ("A", "B")']
    assert flat("(assignee = currentUser() OR assignee = 5)") == ["assignee in (currentUser(), 5)"]
    assert flat("status in (A) OR status = B OR status in (C, D)") == ["status in (A, B, C, D)"]
    assert flat("project = 1 AND (status = A OR status = B)") == ["project = 1", "status in (A, B)"]


@pytest.mark.parametrize("jql,message", [
    ("(assignee = currentUser() OR reporter = currentUser())", "OR between different fields is not supported: assignee = currentUser() OR reporter = currentUser()"),
    ("a = 1 AND (b = 2 AND c = 3 OR d = 4)", "OR between different fields"),
    ("(status != A OR status != B)", "OR is supported only with the operators '=' and 'in'"),
    ("NOT (a = 1 AND b = 2)", "NOT is supported only for one clause"),
    ("NOT text ~ 1 AND NOT a > 1", "JQL operator '>'"),
    ("(a = 1", "unbalanced '(' at position 1"),
    ("a = 1 AND (b = 2", "unbalanced '(' at position 11"),
    ("a = 1)", "unbalanced ')' at position 6"),
    ("a = 1 AND ()", "empty group at position 11"),
])
def test_group_errors_are_clear(jql, message):
    with pytest.raises(UnsupportedJql) as err:
        parse_jql(jql)
    assert message in err.value.message


def test_not_single_clause():
    assert flat("NOT status = A") == ["status != A"]
    assert flat("(NOT status in (A, B))") == ["status not in (A, B)"]
    assert flat("NOT (assignee is EMPTY)") == ["assignee is not EMPTY"]
    assert flat("status not in (A) AND NOT text ~ x") == ["status not in (A)", "text !~ x"]


def test_search_with_groups_and_or(proxy):
    assert set(proxy.keys('(status = "New" OR status = "Review")')) == {"PROJ-1", "PROJ-3"}
    assert set(proxy.keys("(assignee = currentUser() OR assignee = 2) AND statusCategory != Done")) == {"PROJ-1", "PROJ-2", "DEMO-4"}
    assert set(proxy.keys("NOT assignee = currentUser() AND statusCategory != Done")) == {"PROJ-2", "PROJ-3"}
    assert set(proxy.keys("(reporter = currentUser() AND statusCategory != Done) ORDER BY updated DESC")) >= {"PROJ-1"}
    assert set(proxy.keys("(statusCategory != Done) AND (project = proj)")) == {"PROJ-1", "PROJ-2", "PROJ-3"}


def test_search_or_different_fields_is_400_with_text(proxy):
    r = proxy.search("(assignee = currentUser() OR reporter = currentUser())")
    assert r.status_code == 400
    assert "OR between different fields is not supported: assignee = currentUser() OR reporter = currentUser()" in r.json()["errorMessages"][0]
