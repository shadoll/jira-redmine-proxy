"""Configuration: environment variables and one optional YAML file."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

import yaml

CATEGORY_KEYS = ("new", "indeterminate", "done")
KEY_MODES = ("project", "prefix", "id")
KEY_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_TRUE = {"1", "true", "yes", "on"}


def _flag(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    value = env.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in _TRUE


@dataclass(frozen=True)
class Settings:
    allowed_hosts: tuple[str, ...] = ()
    allow_private_hosts: bool = False
    allow_create: bool = False
    allow_assignee_change: bool = False
    allow_priority_change: bool = False
    allow_label_change: bool = False
    allow_title_change: bool = False
    sprint_from_versions: bool = True
    cache_enabled: bool = True
    cache_ttl_lookups: float = 300.0  # projects, statuses, priorities, trackers, versions
    cache_ttl_users: float = 120.0  # current user, project members
    cache_max_entries: int = 500
    key_mode: str = "project"  # "project": WEB-APP-48213; "prefix": <key_prefix>-48213; "id": 48213
    key_prefix: str = "RM"

    def __post_init__(self) -> None:
        if self.key_mode not in KEY_MODES:
            raise ValueError(f"Invalid KEY_MODE '{self.key_mode}'. Use: {', '.join(KEY_MODES)}.")
        if not KEY_PREFIX_RE.match(self.key_prefix):
            raise ValueError(f"Invalid KEY_PREFIX '{self.key_prefix}'. It must match [A-Z][A-Z0-9_]*.")
    # lower-case Redmine status name -> Jira status category key (new | indeterminate)
    status_categories: dict[str, str] = field(default_factory=dict)
    default_status_category: str = "new"
    timeout: float = 30.0
    max_redirects: int = 3

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        hosts = tuple(h.strip().lower().rstrip(".") for h in env.get("ALLOWED_REDMINE_HOSTS", "").split(",") if h.strip())
        categories: dict[str, str] = {}
        default = "new"
        cache_cfg: dict = {}
        yaml_data: dict = {}
        path = env.get("CONFIG_FILE", "").strip()
        if not path and Path("config.yaml").is_file():
            path = "config.yaml"
        if path:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
            yaml_data = data
            cache_cfg = data.get("cache") or {}
            default = str(data.get("default_status_category", "new")).lower()
            for name, key in (data.get("status_categories") or {}).items():
                categories[str(name).strip().lower()] = str(key).strip().lower()
            for key in [default, *categories.values()]:
                if key not in CATEGORY_KEYS:
                    raise ValueError(f"Invalid status category '{key}' in {path}. Use: {', '.join(CATEGORY_KEYS)}.")
            if "done" in categories.values():
                raise ValueError("Do not map a status to 'done' in the config. Closed Redmine statuses are 'done'.")
        ttl_cfg = cache_cfg.get("ttl_seconds") or {}

        def number(env_name: str, yaml_value, default_value: float) -> float:
            raw = env.get(env_name, "").strip()
            return float(raw) if raw else float(yaml_value if yaml_value is not None else default_value)

        return cls(
            allowed_hosts=hosts,
            allow_private_hosts=_flag(env, "ALLOW_PRIVATE_HOSTS"),
            allow_create=_flag(env, "ALLOW_CREATE"),
            allow_assignee_change=_flag(env, "ALLOW_ASSIGNEE_CHANGE"),
            allow_priority_change=_flag(env, "ALLOW_PRIORITY_CHANGE"),
            allow_label_change=_flag(env, "ALLOW_LABEL_CHANGE"),
            allow_title_change=_flag(env, "ALLOW_TITLE_CHANGE"),
            sprint_from_versions=_flag(env, "SPRINT_FROM_VERSIONS", True),
            status_categories=categories,
            default_status_category=default,
            timeout=float(env.get("REDMINE_TIMEOUT", "30")),
            cache_enabled=_flag(env, "CACHE_ENABLED", bool(cache_cfg.get("enabled", True))),
            cache_ttl_lookups=number("CACHE_TTL_SECONDS", ttl_cfg.get("lookups"), 300),
            cache_ttl_users=number("CACHE_USERS_TTL_SECONDS", ttl_cfg.get("users"), 120),
            cache_max_entries=int(number("CACHE_MAX_ENTRIES", cache_cfg.get("max_entries"), 500)),
            key_mode=(env.get("KEY_MODE", "").strip() or str(yaml_data.get("key_mode", "project"))).lower(),
            key_prefix=env.get("KEY_PREFIX", "").strip() or str(yaml_data.get("key_prefix", "RM")),
        )
