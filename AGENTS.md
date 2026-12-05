# AGENTS.md

Rules for agents and contributors in this repository. Write all text in ASD-STE100 Simplified Technical English.

## Purpose

`jira-redmine-proxy` is a FastAPI service. It exposes the Jira Server REST API v2 and translates each call to the
Redmine REST API. The first client is the Orca desktop app (Jira provider, mode "Self-hosted").

## Commands

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest -q          # tests (a fake Redmine is the test double)
.venv/bin/python -m jira_redmine_proxy # run the proxy (needs ALLOWED_REDMINE_HOSTS)
```

Run Python only in `.venv` or in the container. Do not call a real Redmine in tests.

## Layout

| Path | Content |
|---|---|
| `src/jira_redmine_proxy/app.py` | Routes and handlers. One handler for each Jira endpoint. |
| `src/jira_redmine_proxy/target.py` | Parse the Redmine URL from the path. Host allow list. Private address block. |
| `src/jira_redmine_proxy/redmine.py` | Redmine client. Sends the key. Refuses redirects to other hosts. |
| `src/jira_redmine_proxy/jql.py`, `search.py` | JQL parser and JQL-to-Redmine filter builder. |
| `src/jira_redmine_proxy/mapping.py` | Redmine JSON to Jira JSON. |
| `src/jira_redmine_proxy/config.py` | Environment variables and the YAML file. |
| `tests/` | `fake_redmine.py` (test double), contract tests, security tests, JQL tests. |
| `docs/spec.md` | Endpoint map, JQL subset, errors. Keep it in line with the code. |
| `docs/orca-jira-endpoints.md`, `tools/mock_jira_server.py` | Reference: the calls that Orca sends. |
| `charts/jira-redmine-proxy/` | Helm chart. `proxy.*` values map to the environment variables. |
| `tools/bump_version.py` | Writes the version to `pyproject.toml` and `Chart.yaml`. CI uses it. |
| `.github/workflows/` | `ci.yml` (tests, chart lint, image build), `release.yml` (version, image, chart, tag). |

## Rules

1. **Public repository.** Do not write real host names, user names, keys, company names or ticket text in code,
   tests, docs, examples, logs or git history. Use `example.com` values only.
2. **Keys.** The Orca token is the Redmine API key. Pass it in `X-Redmine-API-Key`. Do not store it. Do not write it
   to a log or to an error message.
3. **Host safety.** Each request must pass `check_host`: allow list first, then the private address block.
   An empty `ALLOWED_REDMINE_HOSTS` refuses all requests. Do not follow a redirect to another host.
   A change in `target.py` or `redmine.py` needs a test in `tests/test_target_and_security.py`.
4. **Write limits.** Comment add and status change are always on. Create, assignee, priority, label and title
   changes are off by default and have a config switch. Check the switch before any call to Redmine.
5. **JQL.** An unsupported clause must return a clear 400 error. Never ignore a clause.
6. **Errors.** Return the Jira error body: `{"errorMessages": [...], "errors": {...}}`.
7. **Tests.** Add or change a test for each change in behavior. A new Jira endpoint needs a replay test in
   `tests/test_contract_orca.py`. If tests did not run, say so.
8. **No attribution.** Do not write the name of a tool, model or AI provider in commits, docs or comments.
9. **Git.** Do not commit or push without the approval of the owner.
10. **Version.** `pyproject.toml` is the source of the version. The chart `version` and `appVersion` are always equal
    to it. CI changes them. Change them by hand only with `tools/bump_version.py set X.Y.Z`.
11. **Config and chart.** A new environment variable needs a value in `charts/jira-redmine-proxy/values.yaml` and in
    the Deployment template.
