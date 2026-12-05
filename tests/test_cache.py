import asyncio

import pytest

from fake_redmine import API_KEY
from helpers import Proxy, make_settings
from jira_redmine_proxy.cache import TtlCache, make_owner

OWNER = ("https://redmine.example.com", "abc")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def run(coro):
    return asyncio.run(coro)


# --- unit tests of the cache ----------------------------------------------------------------

def test_hit_miss_and_stats():
    cache = TtlCache(ttls={"lookups": 60})
    calls = []

    async def loader():
        calls.append(1)
        return "v"

    async def go():
        return [await cache.get_or_load("lookups", OWNER, "a", loader) for _ in range(3)]

    assert run(go()) == ["v", "v", "v"]
    assert len(calls) == 1
    assert cache.stats() == {"enabled": True, "hits": 2, "misses": 1, "entries": 1}


def test_ttl_expiry_with_fake_clock():
    clock = Clock()
    cache = TtlCache(ttls={"lookups": 60, "users": 10}, clock=clock)
    calls = []

    async def loader():
        calls.append(1)
        return len(calls)

    async def go():
        a = await cache.get_or_load("lookups", OWNER, "a", loader)
        u = await cache.get_or_load("users", OWNER, "u", loader)
        clock.now += 11  # users expired, lookups still fresh
        a2 = await cache.get_or_load("lookups", OWNER, "a", loader)
        u2 = await cache.get_or_load("users", OWNER, "u", loader)
        clock.now += 60  # everything expired
        a3 = await cache.get_or_load("lookups", OWNER, "a", loader)
        return a, u, a2, u2, a3

    assert run(go()) == (1, 2, 1, 3, 4)


def test_disabled_mode_never_caches():
    cache = TtlCache(enabled=False, ttls={"lookups": 60})
    calls = []

    async def loader():
        calls.append(1)

    async def go():
        for _ in range(3):
            await cache.get_or_load("lookups", OWNER, "a", loader)

    run(go())
    assert len(calls) == 3 and cache.stats()["entries"] == 0


def test_single_flight():
    cache = TtlCache(ttls={"lookups": 60})
    calls = []

    async def loader():
        calls.append(1)
        await asyncio.sleep(0.05)
        return "v"

    async def go():
        return await asyncio.gather(*(cache.get_or_load("lookups", OWNER, "a", loader) for _ in range(10)))

    assert run(go()) == ["v"] * 10
    assert len(calls) == 1


def test_single_flight_shares_errors_and_does_not_cache_them():
    cache = TtlCache(ttls={"lookups": 60})
    calls = []

    async def loader():
        calls.append(1)
        await asyncio.sleep(0.02)
        raise ValueError("boom")

    async def go():
        return await asyncio.gather(*(cache.get_or_load("lookups", OWNER, "a", loader) for _ in range(3)), return_exceptions=True)

    results = run(go())
    assert all(isinstance(r, ValueError) for r in results) and len(calls) == 1
    assert cache.stats()["entries"] == 0


def test_eviction_removes_oldest():
    cache = TtlCache(ttls={"lookups": 60}, max_entries=2)

    async def go():
        for name in ("a", "b", "c"):
            await cache.get_or_load("lookups", OWNER, name, lambda n=name: _value(n))

    run(go())
    assert cache.stats()["entries"] == 2
    assert [k[2] for k in cache._data] == ["b", "c"]


async def _value(v):
    return v


def test_invalidate_clears_owner_only_and_drops_running_load():
    cache = TtlCache(ttls={"lookups": 60})
    other = ("https://redmine.example.com", "zzz")

    async def go():
        await cache.get_or_load("lookups", OWNER, "a", lambda: _value(1))
        await cache.get_or_load("lookups", other, "a", lambda: _value(2))
        cache.invalidate(OWNER)
        assert cache.stats()["entries"] == 1

        async def slow():
            await asyncio.sleep(0.05)
            return "stale"

        task = asyncio.create_task(cache.get_or_load("lookups", OWNER, "b", slow))
        await asyncio.sleep(0.01)
        cache.invalidate(OWNER)  # a write happens while the load runs
        assert await task == "stale"
        assert cache.stats()["entries"] == 1  # the stale result was not stored

    run(go())


def test_owner_never_contains_the_raw_key():
    owner = make_owner("https://redmine.example.com", "secret-key-123")
    assert "secret-key-123" not in repr(owner)
    assert len(owner[1]) == 64


# --- through the proxy ----------------------------------------------------------------------

def test_second_request_does_not_call_redmine_again(proxy):
    for _ in range(3):
        assert proxy.call("GET", "/rest/api/2/project").status_code == 200
        assert proxy.call("GET", "/rest/api/2/priority").status_code == 200
        assert proxy.call("GET", "/rest/api/2/myself").status_code == 200
    assert proxy.upstream("/projects.json") == 1
    assert proxy.upstream("/enumerations/issue_priorities.json") == 1
    assert proxy.upstream("/users/current.json") == 1
    stats = proxy.client.get("/healthz").json()["cache"]
    assert stats["hits"] > 0 and stats["misses"] > 0 and stats["entries"] >= 3


def test_issues_search_comments_and_transitions_are_not_cached(proxy):
    for _ in range(2):
        proxy.call("GET", "/rest/api/2/issue/PROJ-1")
        proxy.call("GET", "/rest/api/2/issue/PROJ-1/comment")
        proxy.call("GET", "/rest/api/2/issue/PROJ-1/transitions")
        proxy.search("statusCategory != Done")
    assert proxy.upstream("/issues/1.json") == 6
    assert proxy.upstream("/issues.json") == 2


def test_members_are_cached_and_ttl_applies():
    clock = Clock()
    p = Proxy(make_settings(cache_ttl_lookups=300, cache_ttl_users=120), clock=clock)
    path = "/rest/api/2/user/assignable/search?issueKey=PROJ-1"
    p.call("GET", path)
    p.call("GET", path)
    assert p.upstream("/memberships.json") == 1
    clock.now += 121
    p.call("GET", path)
    assert p.upstream("/memberships.json") == 2
    assert p.upstream("/projects.json") == 1  # lookups TTL is longer
    clock.now += 200
    p.call("GET", path)
    assert p.upstream("/projects.json") == 2


@pytest.mark.parametrize("method,path,body,settings", [
    ("POST", "/rest/api/2/issue/PROJ-1/comment", {"body": "hi"}, {}),
    ("POST", "/rest/api/2/issue/PROJ-1/transitions", {"transition": {"id": "2"}}, {}),
    ("PUT", "/rest/api/2/issue/PROJ-1/assignee", {"name": "2"}, {"allow_assignee_change": True}),
    ("PUT", "/rest/api/2/issue/PROJ-1", {"fields": {"summary": "x"}}, {"allow_title_change": True}),
    ("PUT", "/rest/api/2/issue/PROJ-1", {"fields": {"priority": {"id": "1"}}}, {"allow_priority_change": True}),
    ("POST", "/rest/api/2/issue", {"fields": {"project": {"id": "10"}, "issuetype": {"id": "1"}, "summary": "s"}},
     {"allow_create": True}),
])
def test_write_clears_the_cache_of_that_user(make_proxy, method, path, body, settings):
    p = make_proxy(**settings)
    p.call("GET", "/rest/api/2/project")
    assert p.client.get("/healthz").json()["cache"]["entries"] >= 1
    assert p.call(method, path, json=body).status_code in (200, 201, 204)
    p.call("GET", "/rest/api/2/project")
    assert p.upstream("/projects.json") == 2


def test_refused_write_does_not_clear_the_cache(proxy):
    proxy.call("GET", "/rest/api/2/project")
    assert proxy.call("PUT", "/rest/api/2/issue/PROJ-1", json={"fields": {"summary": "x"}}).status_code == 403
    proxy.call("GET", "/rest/api/2/project")
    assert proxy.upstream("/projects.json") == 1


def test_two_keys_do_not_share_entries(proxy):
    second = "second-key-0002"
    proxy.call("GET", "/rest/api/2/project")
    assert proxy.upstream("/issue_statuses.json") == 1
    # A different key must reach Redmine again (here Redmine rejects it) and must not see the cached data.
    r = proxy.call("GET", "/rest/api/2/project", headers={"Authorization": f"Bearer {second}"})
    assert r.status_code == 401
    assert proxy.upstream("/issue_statuses.json") == 2
    assert proxy.fake.state.seen_keys[-1] == second
    # The first key still hits its own entry.
    proxy.call("GET", "/rest/api/2/project")
    assert proxy.upstream("/issue_statuses.json") == 2
    assert proxy.client.get("/healthz").json()["cache"]["entries"] == 2  # statuses and projects of the first key only


def test_same_key_on_another_host_does_not_share_entries(make_proxy):
    p = make_proxy(allowed_hosts=("redmine.example.com", "other.example.com"))
    p.call("GET", "/rest/api/2/project")
    p.call("GET", "/rest/api/2/project", base="/https://other.example.com")
    assert p.upstream("/projects.json") == 2


def test_log_has_no_key_and_names_the_group_only(proxy, caplog):
    caplog.set_level("DEBUG")
    proxy.call("GET", "/rest/api/2/project")
    proxy.call("GET", "/rest/api/2/project")
    assert API_KEY not in caplog.text
    assert "cache hit: lookups" in caplog.text and "cache miss: lookups" in caplog.text


def test_disabled_cache_through_the_proxy(make_proxy):
    p = make_proxy(cache_enabled=False)
    p.call("GET", "/rest/api/2/project")
    p.call("GET", "/rest/api/2/project")
    assert p.upstream("/projects.json") == 2
    assert p.client.get("/healthz").json()["cache"] == {"enabled": False, "hits": 0, "misses": 0, "entries": 0}
