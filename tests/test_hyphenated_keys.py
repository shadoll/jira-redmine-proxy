import pytest

from helpers import BASE, HOST, Proxy, make_settings
from jira_redmine_proxy.mapping import parse_key


@pytest.mark.parametrize("key,expected", [
    ("WEB-APP-48213", ("web-app", 48213)),
    ("a-b-c-5", ("a-b-c", 5)),
    ("PROJ-1", ("proj", 1)),
])
def test_parse_key_uses_last_hyphen(key, expected):
    assert parse_key(key) == expected


@pytest.mark.parametrize("key", ["PROJ", "PROJ-", "-5", "PROJ-x", "PROJ-1-"])
def test_parse_key_rejects(key):
    with pytest.raises(Exception):
        parse_key(key)


@pytest.fixture
def hy(proxy):
    state = proxy.fake.state
    state.projects.append({"id": 12, "identifier": "web-app", "name": "Web App"})
    state.make(48213, 12, "Hyphenated project issue", 1, 1)
    return proxy


def test_issue_get_key_is_built_with_hyphens(hy):
    body = hy.call("GET", "/rest/api/2/issue/WEB-APP-48213").json()
    assert body["key"] == "WEB-APP-48213"
    assert body["fields"]["project"]["key"] == "WEB-APP"
    assert hy.call("GET", "/rest/api/2/issue/PROJ-48213").status_code == 404


def test_project_list_has_hyphenated_key(hy):
    assert "WEB-APP" in {p["key"] for p in hy.call("GET", "/rest/api/2/project").json()}


def test_search_by_key_and_project(hy):
    assert hy.keys("key = WEB-APP-48213") == ["WEB-APP-48213"]
    assert hy.keys("project = WEB-APP") == ["WEB-APP-48213"]
    assert hy.keys("key in (WEB-APP-48213, PROJ-1)") and set(hy.keys("key in (WEB-APP-48213, PROJ-1)")) == {"WEB-APP-48213", "PROJ-1"}


def test_a_b_c_project(hy):
    state = hy.fake.state
    state.projects.append({"id": 13, "identifier": "a-b-c", "name": "ABC"})
    state.make(5000, 13, "abc issue", 1, 1)
    assert hy.call("GET", "/rest/api/2/issue/A-B-C-5000").json()["key"] == "A-B-C-5000"
    assert hy.keys("key = a-b-c-5000") == ["A-B-C-5000"]


@pytest.mark.parametrize("base", [BASE, f"/https:/{HOST}", f"/{HOST}", f"/https%3A%2F%2F{HOST}"])
def test_browse_redirects_without_token(proxy, base):
    r = proxy.client.get(f"{base}/browse/WEB-APP-48213", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == f"https://{HOST}/issues/48213"
    assert proxy.fake.state.seen_keys == []


def test_browse_keeps_sub_path(make_proxy):
    p = make_proxy()
    r = p.client.get(f"/https://{HOST}/redmine/browse/PROJ-7", follow_redirects=False)
    assert r.headers["location"] == f"https://{HOST}/redmine/issues/7"


@pytest.mark.parametrize("key", ["PROJ", "PROJ-x", "PROJ-1-", "-3"])
def test_browse_bad_key_is_404_text(proxy, key):
    r = proxy.client.get(f"{BASE}/browse/{key}", follow_redirects=False)
    assert r.status_code == 404
    assert "location" not in r.headers
    assert r.headers["content-type"].startswith("text/plain")


def test_browse_host_not_allowed_is_not_redirected(proxy):
    r = proxy.client.get("/https://evil.example.net/browse/PROJ-1", follow_redirects=False)
    assert r.status_code == 403 and "location" not in r.headers


def test_browse_empty_allow_list_is_refused():
    p = Proxy(make_settings(allowed_hosts=()))
    r = p.client.get(f"{BASE}/browse/PROJ-1", follow_redirects=False)
    assert r.status_code == 403 and "location" not in r.headers


def test_browse_private_address_is_refused():
    async def resolver(host, port):
        return ["10.0.0.5"]
    p = Proxy(make_settings(), resolver=resolver)
    assert p.client.get(f"{BASE}/browse/PROJ-1", follow_redirects=False).status_code == 403


def test_browse_userinfo_and_bad_target_are_not_redirected(proxy):
    for base in ("/https://user:pw@" + HOST, "/ftp://" + HOST):
        r = proxy.client.get(f"{base}/browse/PROJ-1", follow_redirects=False)
        assert r.status_code in (403, 404) and "location" not in r.headers
