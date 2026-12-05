import pytest

from helpers import BASE, HOST, Proxy, make_settings, public_resolver
from fake_redmine import API_KEY
from jira_redmine_proxy.target import parse_target


@pytest.mark.parametrize("raw", [
    f"https://{HOST}", f"https:/{HOST}", HOST, f"https%3A%2F%2F{HOST}", f"https%3A/{HOST}", f"/https://{HOST}/", f"HTTPS://{HOST.upper()}",
])
def test_target_forms(raw):
    assert parse_target(raw) == f"https://{HOST}"


def test_target_keeps_port_and_subpath():
    assert parse_target("http://redmine.example.com:8080/redmine/") == "http://redmine.example.com:8080/redmine"


@pytest.mark.parametrize("raw", ["", "ftp://x.example.com", "https://user:pw@x.example.com", "https://x.example.com?a=1", "https://"])
def test_target_rejects(raw):
    with pytest.raises(Exception):
        parse_target(raw)


@pytest.mark.parametrize("prefix", [f"/https://{HOST}", f"/https:/{HOST}", f"/{HOST}", f"/https%3A%2F%2F{HOST}"])
def test_all_path_forms_reach_redmine(proxy, prefix):
    r = proxy.call("GET", "/rest/api/2/myself", base=prefix)
    assert r.status_code == 200, r.text
    assert r.json()["displayName"] == "Test User"


def test_empty_allow_list_refuses_everything():
    p = Proxy(make_settings(allowed_hosts=()))
    r = p.call("GET", "/rest/api/2/myself")
    assert r.status_code == 403
    assert "ALLOWED_REDMINE_HOSTS" in r.json()["errorMessages"][0]
    assert p.fake.state.seen_keys == []


def test_host_not_in_list_is_refused(proxy):
    r = proxy.call("GET", "/rest/api/2/myself", base="/https://other.example.com")
    assert r.status_code == 403
    assert proxy.fake.state.seen_keys == []


def test_wildcard_allow_entry():
    p = Proxy(make_settings(allowed_hosts=("*.example.com",)))
    assert p.call("GET", "/rest/api/2/myself").status_code == 200
    assert p.call("GET", "/rest/api/2/myself", base="/https://example.com").status_code == 403


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "192.168.1.9", "169.254.169.254", "::1", "fd00::1", "::ffff:10.0.0.1", "100.64.0.1"])
def test_private_addresses_blocked(address):
    async def resolver(host, port):
        return [address]
    p = Proxy(make_settings(), resolver=resolver)
    r = p.call("GET", "/rest/api/2/myself")
    assert r.status_code == 403
    assert "ALLOW_PRIVATE_HOSTS" in r.json()["errorMessages"][0]
    assert p.fake.state.seen_keys == []


def test_private_addresses_allowed_by_switch():
    p = Proxy(make_settings(allow_private_hosts=True))
    assert p.call("GET", "/rest/api/2/myself").status_code == 200


def test_ip_literal_host_needs_allow_list_and_switch():
    p = Proxy(make_settings(allowed_hosts=("10.1.2.3",)))
    assert p.call("GET", "/rest/api/2/myself", base="/http://10.1.2.3").status_code == 403
    p = Proxy(make_settings(allowed_hosts=("10.1.2.3",), allow_private_hosts=True))
    assert p.call("GET", "/rest/api/2/myself", base="/http://10.1.2.3").status_code == 200


def test_missing_or_wrong_scheme_token_is_401(proxy):
    assert proxy.call("GET", "/rest/api/2/myself", headers={}).status_code == 401
    assert proxy.call("GET", "/rest/api/2/myself", headers={"Authorization": "Basic abc"}).status_code == 401


def test_wrong_key_is_rejected_by_redmine(proxy):
    r = proxy.call("GET", "/rest/api/2/myself", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_token_is_sent_as_redmine_header_and_not_logged(proxy, caplog):
    caplog.set_level("DEBUG")
    proxy.call("GET", "/rest/api/2/myself")
    assert proxy.fake.state.seen_keys == [API_KEY]
    assert API_KEY not in caplog.text


def test_redirect_to_other_host_is_refused(proxy):
    r = proxy.call("GET", "/rest/api/2/myself", base=f"/https://{HOST}/redirect")
    assert r.status_code == 502
    assert "redirect" in r.json()["errorMessages"][0].lower()
    assert "evil.example.net" not in proxy.fake.state.seen_keys


def test_unknown_path_and_endpoint(proxy):
    assert proxy.client.get("/nothing").status_code == 404
    r = proxy.call("GET", "/rest/api/2/dashboard")
    assert r.status_code == 404
    assert r.json()["errorMessages"]


def test_healthz(proxy):
    from jira_redmine_proxy import __version__

    body = proxy.client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["version"] == __version__ != "0.0.0"
