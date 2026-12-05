import httpx
from fastapi.testclient import TestClient

from fake_redmine import API_KEY, build
from jira_redmine_proxy.app import create_app
from jira_redmine_proxy.config import Settings

HOST = "redmine.example.com"
BASE = f"/https://{HOST}"


async def public_resolver(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


def make_settings(**overrides) -> Settings:
    values = dict(allowed_hosts=(HOST,), status_categories={"in progress": "indeterminate", "review": "indeterminate"})
    values.update(overrides)
    return Settings(**values)


class Proxy:
    def __init__(self, settings: Settings, resolver=public_resolver, clock=None):
        self.fake = build()
        self.app = create_app(settings, transport=httpx.ASGITransport(app=self.fake), resolver=resolver, **({'clock': clock} if clock else {}))
        self.client = TestClient(self.app)
        self.headers = {"Authorization": f"Bearer {API_KEY}"}

    def call(self, method: str, path: str, base: str = BASE, headers: dict | None = None, **kw):
        return self.client.request(method, base + path, headers=self.headers if headers is None else headers, **kw)

    def upstream(self, needle: str) -> int:
        return sum(1 for c in self.fake.state.calls if needle in c)

    def search(self, jql: str, **extra):
        return self.call("POST", "/rest/api/2/search", json={"jql": jql, "maxResults": 50, **extra})

    def keys(self, jql: str) -> list[str]:
        r = self.search(jql)
        assert r.status_code == 200, r.text
        return [i["key"] for i in r.json()["issues"]]
