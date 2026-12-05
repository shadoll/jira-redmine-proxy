# jira-redmine-proxy

A proxy that exposes the **Jira Server REST API v2** and translates the calls to the **Redmine REST API**.
Use it when a tool supports Jira but your team uses Redmine. The first target client is the Orca desktop app
(Jira provider, mode "Self-hosted", personal access token).

Status: version 0.1. Read, comment add and status change work. Other writes are off by default.

## How it works

```
Orca  --Jira API v2-->  jira-redmine-proxy  --Redmine REST-->  Redmine
      Bearer <key>                           X-Redmine-API-Key: <key>
```

- The proxy keeps no key and no state. The Jira token that the client sends is the Redmine API key.
- The Redmine URL is part of the base URL that you type in the client.

## Quick start

1. Get a Redmine API key: Redmine, "My account", "API access key". The REST API must be on in Redmine.
2. Start the proxy:

   ```sh
   export ALLOWED_REDMINE_HOSTS=redmine.example.com
   uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e .
   .venv/bin/python -m jira_redmine_proxy
   ```

   Or use Docker: copy `docker-compose.example.yml` to `docker-compose.yml`, edit it, and run `docker compose up -d`.
   A ready image is `ghcr.io/shadoll/jira-redmine-proxy:<version>`. For Kubernetes, see "Kubernetes (Helm)".
3. In the client, use the Jira mode "Self-hosted". Set the base URL to:

   ```
   http://localhost:8099/https://redmine.example.com
   ```

   Set the token to the Redmine API key.

Accepted URL forms after the proxy address: `https://host`, `https:/host`, `host` (https is assumed), and the
percent-encoded form. A Redmine in a sub-path works too: `http://localhost:8099/https://example.com/redmine`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `ALLOWED_REDMINE_HOSTS` | empty | Comma list of Redmine host names. `*.example.com` matches sub-domains. **If empty, all requests are refused.** |
| `ALLOW_PRIVATE_HOSTS` | `false` | Allow hosts that resolve to private, loopback or link-local addresses. |
| `ALLOW_CREATE` | `false` | Allow issue creation. |
| `ALLOW_ASSIGNEE_CHANGE` | `false` | Allow assignee change. |
| `ALLOW_PRIORITY_CHANGE` | `false` | Allow priority change. |
| `ALLOW_LABEL_CHANGE` | `false` | Reserved. Redmine has no labels, so a label change still returns 400. |
| `ALLOW_TITLE_CHANGE` | `false` | Allow title (summary) change. |
| `SPRINT_FROM_VERSIONS` | `true` | Map Redmine versions to Jira sprints (see below). Set `false` to make `sprint` unsupported. |
| `CACHE_ENABLED` | `true` | Cache lookups that change rarely (see "Cache"). |
| `CACHE_TTL_SECONDS` | `300` | TTL of the group "lookups": projects, statuses, priorities, trackers, versions. |
| `CACHE_USERS_TTL_SECONDS` | `120` | TTL of the group "users": current user, project members (assignable users, user search). |
| `CACHE_MAX_ENTRIES` | `500` | Maximum entries. The oldest entry is removed first. |
| `KEY_MODE` | `project` | Format of the Jira issue key: `project` (`PROJ-123`), `prefix` (`RM-123`) or `id` (`123`). See "Issue keys". |
| `KEY_PREFIX` | `RM` | Prefix for `KEY_MODE=prefix` (ignored in the other modes). Must match `[A-Z][A-Z0-9_]*`. A bad value stops the proxy at start. |
| `CONFIG_FILE` | `config.yaml` if present | Path of the YAML file. |
| `HOST`, `PORT` | `127.0.0.1`, `8099` | Listen address. The Docker image sets `HOST=0.0.0.0`. |
| `REDMINE_TIMEOUT` | `30` | Timeout for a Redmine call, in seconds. |
| `LOG_LEVEL` | `INFO` | Log level. The log has no keys and no ticket text. A refused search (400 or 404) writes one WARNING line with the error and the JQL text. |

A disabled action returns `403` with a Jira-style error that names the switch.

The YAML file maps Redmine statuses to Jira status categories (see `config.example.yaml`). Closed Redmine statuses
are always category "Done". Other statuses use the table, then `default_status_category`.

## Issue keys

| `KEY_MODE` | Key of Redmine issue 48213 in project `web-app` | Reading a key |
|---|---|---|
| `project` (default) | `WEB-APP-48213` | The number is the issue id. The text before it must match the project identifier, or the answer is 404. |
| `prefix` | `RM-48213` | The number is the issue id. The prefix text is ignored, so an old key such as `WEB-APP-48213` still works. |
| `id` | `48213` | The number is the issue id. The prefix text is ignored. `RM-48213` and `WEB-APP-48213` still work. |

**Warning:** the mode `id` is an experiment. A Jira client can reject a key that does not match the Jira key pattern
(letters, a hyphen, digits). Client support for a bare numeric key is not verified. The mode `prefix` is the safe choice.

A bare number is accepted as a key in all modes. In JQL, `key`, `issuekey`, `issue` and `id` read a key. Other clauses,
for example `text ~ 48213`, do not: `text` searches the title.

The key is used in the list, the detail view, "Copy key" and the branch name of the client. The key has a prefix and a
number because a Jira client can check the Jira key pattern. The Jira project object and the project list always keep the
Redmine project identifier as the project key. The filter `project = X` and issue creation use it. The link
`/<redmine-url>/browse/<KEY>` uses the number in both modes.

## Cache

The proxy keeps an in-memory cache for data that changes rarely. This removes most repeated Redmine calls.

- **Cached:** projects, issue statuses, priorities, trackers, versions (group "lookups"); the current user and the
  project members (group "users").
- **Not cached:** issues, search results, comments, transitions, attachments.
- **Key:** Redmine host plus the SHA-256 hash of the API key. One user never gets the data of another user. The raw
  key is not stored. The cache is memory only: it is not written to disk and not logged. It is empty after a restart.
- **Write:** a write through the proxy (comment, status change, assignee, priority, title, create) clears all cache
  entries of that user. A write that the proxy refuses does not clear the cache. A change made directly in Redmine
  shows after the TTL.
- **Single flight:** when two requests ask for the same missing entry at the same time, one Redmine call is made.
- **Statistics:** `GET /healthz` shows `cache.hits`, `cache.misses` and `cache.entries`. A debug log line (`LOG_LEVEL=DEBUG`)
  shows `cache hit` or `cache miss` with the group name only.
- **YAML:** the same settings can be in the YAML file: `cache: {enabled: true, max_entries: 500, ttl_seconds: {lookups: 300, users: 120}}`.
  An environment variable has priority.

## Sprints

Redmine has no sprints. The proxy maps a Redmine version (target version) to a Jira sprint. Version status `open` and
`locked` give state `active`, and `closed` gives `closed`. `sprint in openSprints()` selects the issues of the open and
locked versions. This fits a Redmine where versions are iterations. If your versions are releases, the "Current sprint"
filter shows the issues of all open versions. Set `SPRINT_FROM_VERSIONS=false` to turn the mapping off.

## Open in browser

The client builds the link `<base URL>/browse/<KEY>`. The proxy answers `GET /<redmine-url>/browse/<KEY>` with a 302
redirect to `<redmine-url>/issues/<id>`. The route needs no token. It checks the host allow list first and redirects
only to an allowed host and only to `/issues/<digits>`. A bad key returns 404.

## Supported features

Read: current user, projects, fields, priorities, statuses, search (JQL subset), issue detail, comments, transitions,
assignable users, create metadata. Write: comment add, status change (transition). Boards, sprints and saved filters
return empty lists. JQL parentheses, `AND`, `NOT` for one clause, and `OR` on one field (`=` or `in`) are supported; `OR` between different fields returns a clear 400. See `docs/spec.md` for the full endpoint map, the JQL subset and the error table.

## Security

- The proxy sends requests only to hosts in `ALLOWED_REDMINE_HOSTS`.
- It blocks private and link-local addresses unless `ALLOW_PRIVATE_HOSTS=true`.
- It refuses redirects to other hosts.
- Run the proxy on a trusted network or behind TLS. The token is in the `Authorization` header between the client
  and the proxy.
- Known limit: the address check resolves the host name before the call. A DNS change between the check and the
  call is not prevented.

## Kubernetes (Helm)

The chart is in `charts/jira-redmine-proxy` and in the registry `oci://ghcr.io/shadoll/charts`.

```sh
helm install jira-redmine-proxy oci://ghcr.io/shadoll/charts/jira-redmine-proxy \
  --version <version> \
  --set 'proxy.allowedRedmineHosts={redmine.example.com}'
```

- `proxy.*` values set the environment variables of "Configuration". `configFile` is the YAML file (a ConfigMap).
- `proxy.allowedRedmineHosts` is required. With an empty list the chart does not render.
- The pod runs as UID 10001 with a read-only root file system and no capabilities.
- The client sends the Redmine API key in the `Authorization` header. Use TLS on the ingress (`ingress.tls`).
- The cache is in memory for each pod. More replicas give more cache misses, not wrong data.

See `charts/jira-redmine-proxy/values.yaml` for all values.

## Release

GitHub Actions do the release (`.github/workflows/release.yml`). A pull request runs `ci.yml`: tests, chart lint and
an image build with a smoke test.

Each push to `main` (not only docs) makes a release:

1. CI runs the tests.
2. The version is set:
   - if tag `v<version in pyproject.toml>` does not exist, that version is released (set a minor or major version by hand);
   - if the tag exists, the patch version is increased;
   - a manual run ("Run workflow") can select `patch`, `minor` or `major`.
3. `tools/bump_version.py` writes the version to `pyproject.toml` and to `Chart.yaml` (`version` and `appVersion`).
4. The image is built for `linux/amd64` and `linux/arm64` and pushed to `ghcr.io/shadoll/jira-redmine-proxy` with the
   tags `<version>`, `<major>.<minor>`, `latest` and `sha-<commit>`.
5. The chart is pushed to `oci://ghcr.io/shadoll/charts`.
6. The commit `Release v<version> [skip ci]` and the tag `v<version>` are pushed to `main`.
7. A GitHub release is made with the chart package.

`GET /healthz` shows the running version.

## Development

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q
```

Tests use a fake Redmine and do not need a network. `docs/orca-jira-endpoints.md` lists the calls that the client
sends. `tools/mock_jira_server.py` is the reference mock.

## License

MIT. See `LICENSE`.
