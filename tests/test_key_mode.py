import pytest

from helpers import HOST, Proxy, make_settings
from jira_redmine_proxy.config import Settings


@pytest.fixture
def pre(make_proxy):
    return make_proxy(key_mode="prefix", key_prefix="RM")


@pytest.fixture
def hy_pre(pre):
    state = pre.fake.state
    state.projects.append({"id": 12, "identifier": "web-app", "name": "Web App"})
    state.make(48213, 12, "Hyphenated project issue", 1, 1)
    return pre


# --- config ---------------------------------------------------------------------------------

def test_defaults_keep_project_mode():
    s = Settings.from_env({})
    assert (s.key_mode, s.key_prefix) == ("project", "RM")


def test_env_and_yaml(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("key_mode: prefix\nkey_prefix: ABC\n")
    s = Settings.from_env({"CONFIG_FILE": str(cfg)})
    assert (s.key_mode, s.key_prefix) == ("prefix", "ABC")
    s = Settings.from_env({"CONFIG_FILE": str(cfg), "KEY_MODE": "PROJECT", "KEY_PREFIX": "Z_9"})
    assert (s.key_mode, s.key_prefix) == ("project", "Z_9")


@pytest.mark.parametrize("env", [
    {"KEY_PREFIX": "rm"}, {"KEY_PREFIX": "1RM"}, {"KEY_PREFIX": "R-M"}, {"KEY_PREFIX": "R M"}, {"KEY_MODE": "short"},
])
def test_bad_value_is_refused_at_start(env):
    with pytest.raises(ValueError):
        Settings.from_env(env)


def test_bad_value_is_refused_for_direct_settings():
    with pytest.raises(ValueError):
        Settings(key_prefix="bad prefix")


# --- project mode (unchanged) ---------------------------------------------------------------

def test_project_mode_still_strict(proxy):
    assert proxy.call("GET", "/rest/api/2/issue/PROJ-1").json()["key"] == "PROJ-1"
    assert proxy.call("GET", "/rest/api/2/issue/RM-1").status_code == 404
    assert proxy.keys("key = RM-1") == []


# --- prefix mode ----------------------------------------------------------------------------

def test_issue_get_builds_prefix_key(pre):
    body = pre.call("GET", "/rest/api/2/issue/RM-1").json()
    assert body["key"] == "RM-1" and body["id"] == "1"
    assert body["fields"]["project"]["key"] == "PROJ"  # project key is not changed


@pytest.mark.parametrize("key", ["RM-1", "PROJ-1", "OTHER-1", "x-y-z-1", "DEMO-1"])
def test_any_prefix_text_is_ignored(pre, key):
    r = pre.call("GET", f"/rest/api/2/issue/{key}")
    assert r.status_code == 200 and r.json()["key"] == "RM-1"


def test_hyphenated_project_old_key_and_new_key(hy_pre):
    for key in ("RM-48213", "WEB-APP-48213"):
        body = hy_pre.call("GET", f"/rest/api/2/issue/{key}").json()
        assert body["key"] == "RM-48213"
        assert body["fields"]["project"]["key"] == "WEB-APP"


def test_bad_keys_still_404(pre):
    for key in ("garbage", "RM-", "RM-x", "RM-99999"):
        assert pre.call("GET", f"/rest/api/2/issue/{key}").status_code == 404


def test_search_results_and_key_clauses(hy_pre):
    assert hy_pre.keys("key = RM-48213") == ["RM-48213"]
    assert hy_pre.keys("key = WEB-APP-48213") == ["RM-48213"]
    assert hy_pre.keys("key = WHATEVER-48213") == ["RM-48213"]
    assert set(hy_pre.keys("key in (RM-1, OLD-2)")) == {"RM-1", "RM-2"}
    assert set(hy_pre.keys("key != RM-1 AND project = PROJ")) == {"RM-2", "RM-3"}
    assert hy_pre.keys("project = WEB-APP") == ["RM-48213"]
    assert {k for k in hy_pre.keys("")} == {"RM-1", "RM-2", "RM-3", "RM-4", "RM-5", "RM-48213"}


def test_all_issue_routes_accept_prefix_keys(make_proxy):
    p = make_proxy(key_mode="prefix", allow_assignee_change=True, allow_title_change=True)
    assert p.call("POST", "/rest/api/2/issue/RM-1/comment", json={"body": "hi"}).status_code == 201
    assert p.call("GET", "/rest/api/2/issue/RM-1/comment").json()["total"] == 1
    assert p.call("GET", "/rest/api/2/issue/RM-1/transitions").status_code == 200
    assert p.call("POST", "/rest/api/2/issue/RM-1/transitions", json={"transition": {"id": "2"}}).status_code == 204
    assert p.call("PUT", "/rest/api/2/issue/RM-1/assignee", json={"name": "2"}).status_code == 204
    assert p.call("PUT", "/rest/api/2/issue/RM-1", json={"fields": {"summary": "x"}}).status_code == 204
    assert p.call("GET", "/rest/api/2/user/assignable/search?issueKey=RM-1").status_code == 200


def test_create_response_and_parent_use_prefix_key(make_proxy):
    p = make_proxy(key_mode="prefix", allow_create=True)
    r = p.call("POST", "/rest/api/2/issue", json={"fields": {"project": {"key": "PROJ"}, "issuetype": {"id": "1"}, "summary": "s"}})
    assert r.status_code == 201 and r.json()["key"] == "RM-6"
    p.fake.state.issues[2]["parent"] = {"id": 1}
    assert p.call("GET", "/rest/api/2/issue/RM-2").json()["fields"]["parent"]["key"] == "RM-1"


def test_parent_key_in_project_mode(proxy):
    proxy.fake.state.issues[2]["parent"] = {"id": 1}
    assert proxy.call("GET", "/rest/api/2/issue/PROJ-2").json()["fields"]["parent"]["key"] == "PROJ-1"


@pytest.mark.parametrize("mode", ["project", "prefix"])
@pytest.mark.parametrize("key,number", [("RM-48213", 48213), ("WEB-APP-48213", 48213), ("a-b-c-5", 5)])
def test_browse_redirect_in_both_modes(make_proxy, mode, key, number):
    p = make_proxy(key_mode=mode)
    r = p.client.get(f"/https://{HOST}/browse/{key}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"https://{HOST}/issues/{number}"


def test_custom_prefix(make_proxy):
    p = make_proxy(key_mode="prefix", key_prefix="TASK_X")
    assert p.call("GET", "/rest/api/2/issue/TASK_X-1").json()["key"] == "TASK_X-1"
