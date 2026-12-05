from jira_redmine_proxy.config import Settings


def test_cache_defaults():
    s = Settings.from_env({})
    assert (s.cache_enabled, s.cache_ttl_lookups, s.cache_ttl_users, s.cache_max_entries) == (True, 300, 120, 500)


def test_cache_env_overrides_yaml(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("cache:\n  enabled: false\n  max_entries: 10\n  ttl_seconds:\n    lookups: 60\n    users: 30\n")
    s = Settings.from_env({"CONFIG_FILE": str(cfg)})
    assert (s.cache_enabled, s.cache_ttl_lookups, s.cache_ttl_users, s.cache_max_entries) == (False, 60, 30, 10)
    s = Settings.from_env({"CONFIG_FILE": str(cfg), "CACHE_ENABLED": "true", "CACHE_TTL_SECONDS": "5",
                           "CACHE_USERS_TTL_SECONDS": "6", "CACHE_MAX_ENTRIES": "7"})
    assert (s.cache_enabled, s.cache_ttl_lookups, s.cache_ttl_users, s.cache_max_entries) == (True, 5, 6, 7)
