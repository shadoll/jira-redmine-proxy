# Specification: Jira API v2 to Redmine REST

Version 0.1. The client sends the calls that `docs/orca-jira-endpoints.md` lists.

## Request path and auth

- Path: `/<redmine-url>/rest/api/2/...` or `/<redmine-url>/rest/agile/1.0/...`. The text before `/rest/` is the
  Redmine URL (full URL, collapsed scheme `https:/host`, host only, or percent-encoded). A sub-path is allowed.
- Header `Authorization: Bearer <key>` is required. The proxy sends `<key>` to Redmine as `X-Redmine-API-Key`.
- Order of checks: path, host allow list, private address block, token, JSON body.

## Identifiers

| Jira | Redmine |
|---|---|
| Project `id` | Project numeric id |
| Project `key` | Project identifier in upper case (`proj` becomes `PROJ`) |
| Issue `id` | Issue numeric id |
| Issue key, `KEY_MODE=project`: `PROJ-123`, `WEB-APP-48213` (the id is the text after the last hyphen) | Issue id `123`. The project identifier must be `proj`, or the answer is 404. |
| User `name`, `key`, `accountId` | User numeric id (as text) |
| Transition `id` | Target status id |
| Issue key, `KEY_MODE=prefix`: `<KEY_PREFIX>-123` | Issue id `123`. The text before the last hyphen is ignored in every route (a bare number has no prefix and is accepted in all three modes) (issue, comment, transitions, assignee, `PUT`, search `key`, browse). Old project-style keys are accepted. |
| Issue key, `KEY_MODE=id`: `123` | Issue id `123`. The key in every response is the bare id. `KEY_PREFIX` is ignored. Old keys (`RM-123`, `PROJ-123`) are accepted. Experiment: a client can reject a key without a prefix. |
| Issue type | Tracker |

Keys are built in one place (`Ctx.key`): the issue key, the parent key and the create response. The project object and the
project list are not changed by `KEY_MODE`. `KEY_PREFIX` must match `[A-Z][A-Z0-9_]*`. `KEY_MODE` is `project`, `prefix` or `id`. A bad `KEY_MODE` or `KEY_PREFIX`
stops the proxy at start. In prefix mode a `key` clause in JQL does not limit the project.

## Endpoint map

| Jira call | Redmine call | Note |
|---|---|---|
| `GET /myself` | `GET /users/current.json` | |
| `GET /serverInfo` | none | Static |
| `GET /project` | `GET /projects.json` | All pages |
| `GET /project/{key}/versions` | `GET /projects/{id}/versions.json` | Redmine versions as Jira versions |
| `GET /field` | none | Static list (Sprint, Story points) |
| `GET /priority` | `GET /enumerations/issue_priorities.json` | |
| `GET /status` | `GET /issue_statuses.json` | |
| `POST` or `GET /search` | `GET /issues.json` | JQL subset below. `maxResults` is at most 100. |
| `GET /issue/{key}` | `GET /issues/{id}.json?include=attachments` | `fields` parameter is applied. `renderedFields` is escaped plain text. |
| `GET /issue/{key}/comment` | `GET /issues/{id}.json?include=journals` | Only journals with notes. `orderBy=-created` reverses. |
| `POST /issue/{key}/comment` | `PUT /issues/{id}.json` (`notes`) | Always on |
| `GET /issue/{key}/transitions` | `GET /issues/{id}.json?include=allowed_statuses` | Needs Redmine 5.0 or later. Older: all statuses. |
| `POST /issue/{key}/transitions` | `PUT /issues/{id}.json` (`status_id`) | Always on. A Redmine workflow refusal gives 400. |
| `GET /issue/createmeta/{project}/issuetypes` | `GET /projects/{id}.json?include=trackers` | |
| `GET /issue/createmeta/{project}/issuetypes/{type}` | `GET /enumerations/issue_priorities.json` | Fields: summary, description, priority |
| `POST /issue` | `POST /issues.json` | `ALLOW_CREATE` |
| `PUT /issue/{key}` | `PUT /issues/{id}.json` | One switch for each field (see below) |
| `PUT /issue/{key}/assignee` | `PUT /issues/{id}.json` (`assigned_to_id`) | `ALLOW_ASSIGNEE_CHANGE`. `null` clears. |
| `GET /user/assignable/search`, `GET /user/search` | `GET /projects/{id}/memberships.json` | Groups are skipped. Without issue or project: current user only. |
| `GET /filter/favourite`, `/filter/my` | none | `[]` |
| `GET /filter/search` | none | Empty page |
| `GET /filter/{id}` | none | 404 |
| `GET /agile/1.0/sprint/{id}` | `GET /versions/{id}.json` | 404 when `SPRINT_FROM_VERSIONS=false` |
| `GET /agile/1.0/board` | none | Empty page |
| `GET /agile/1.0/board/{id}/sprint\|epic\|version` | none | Empty page |
| `GET /agile/1.0/board/{id}/issue\|backlog`, `sprint/{id}/issue` | none | Empty issue page |

| `GET /<redmine-url>/browse/{key}` | none | Browser link. 302 to `<redmine-url>/issues/{id}`. No token. Host checks apply. Bad key: 404 text. |

Other endpoints return 404 with a Jira-style error.

## Field mapping

| Jira field | Redmine source |
|---|---|
| `summary` | `subject` |
| `description` | `description` (Textile text, not converted) |
| `status` | `status`. Category: closed = `done`, else the YAML table, else the default. |
| `issuetype` | `tracker` |
| `priority` | `priority` |
| `assignee`, `reporter` | `assigned_to`, `author` |
| `fixVersions` | `fixed_version` (id and name only; Redmine does not send the version status in the issue, so `archived` is false. The versions endpoint sets it from the status.) |
| `labels` | Always `[]`. Redmine has no labels. |
| `created`, `updated` | `created_on`, `updated_on` (format `YYYY-MM-DDThh:mm:ss.000+0000`) |
| `timeoriginalestimate` | `estimated_hours` times 3600 |
| `timeestimate` | (`estimated_hours` minus `spent_hours`) times 3600, at least 0 |
| `parent` | `parent` (id and key only) |
| `attachment` | `attachments` |
| `customfield_10020` (Sprint) | One sprint from `fixed_version` (`id`, `name`, `state`, `boardId` = project id, `endDate` from the due date), else `null`. `null` when `SPRINT_FROM_VERSIONS=false`. |
| `customfield_10016` (Story points) | Always `null` |

## JQL subset

A query is an expression of clauses, then an optional `ORDER BY`.

Grouping rules:

| Form | Result |
|---|---|
| `(a AND b)`, `((a AND b) AND c)`, `(a)` | A group of `AND` clauses is flattened into the parent `AND` list. |
| `(f = x OR f = y)`, `f in (x) OR f = y` | `OR` on ONE field with `=` or `in` becomes `f in (x, y)`. |
| `a OR b` on different fields | 400: `OR between different fields is not supported: <clause text>`. Redmine has no single filter for it. The proxy does not run separate queries and merge them, so sort and paging stay exact. |
| `OR` with `!=`, `not in`, `~` or another operator | 400: `OR is supported only with the operators '=' and 'in' on one field`. |
| `NOT clause` | The negative form: `=` to `!=`, `in` to `not in`, `~` to `!~`, `is EMPTY` to `is not EMPTY`. |
| `NOT` on a group of many clauses | 400. |
| Parentheses in a quoted string | Text. They are not grouping. |
| Unbalanced `(` or `)`, empty `()` | 400 with the position (counted from 1). |

Orca wraps the clauses of the selected tab in parentheses when a project is selected, for example
`project = "116" AND (assignee = currentUser() AND statusCategory != Done) ORDER BY updated DESC`.

| Clause | Redmine filter |
|---|---|
| `assignee`, `reporter` with `=`, `!=`, `in`, `not in` | `assigned_to_id`, `author_id`. Value: `currentUser()`, the numeric id, or the login or name of the current user. |
| `assignee is EMPTY`, `assignee is not EMPTY` | `assigned_to_id` with `!*`, `*` |
| `statusCategory` with `=`, `!=`, `in`, `not in` | Set of status ids. `Done` is the closed statuses. `To Do` and `In Progress` come from the YAML table. |
| `status` with `=`, `!=`, `in`, `not in` | Set of status ids (match by name). |
| `project` with `=`, `!=`, `in`, `not in` | `project_id`. Match by project identifier (any case), then numeric id, then project name. A name matches only if it is unique, else 400. |
| `key`, `issuekey`, `issue`, `id` with `=`, `!=`, `in`, `not in` | `issue_id`. The project prefix limits the project. |
| `text ~ "x*"`, `summary ~ "x"`, `!~` | `subject` contains. Wildcards `*` and `?` are removed. Only the title is searched. |
| `sprint` with `=`, `!=`, `in`, `not in`, `is EMPTY`, `is not EMPTY`, and `openSprints()`, `closedSprints()`, `futureSprints()` | `fixed_version_id`, same as `fixVersion`. `openSprints()` is the open and locked versions, `closedSprints()` the closed versions, `futureSprints()` none. Needs `SPRINT_FROM_VERSIONS=true` (default). Not combined with `fixVersion` in one query. |
| `fixVersion` with `=`, `!=`, `in`, `not in`, `is EMPTY`, `is not EMPTY` | `fixed_version_id`. Match by version name (not case sensitive) or id, in all visible projects. A name that exists in many projects matches all of them. |
| `priority`, `issuetype` with `=`, `!=`, `in`, `not in` | `priority_id`, `tracker_id` |
| `ORDER BY` `updated`, `created`, `priority`, `key`, `status`, `summary`, `assignee`, `reporter`, `project` | `sort` |

The status clauses (`status`, `statusCategory`) and the `project` clauses are combined as sets. A set that is empty
gives an empty result. Each other field can appear once. Default order: `updated DESC`.

Not supported (400 with a clear message): `OR` of different fields, `labels`, `created`, `updated`, other fields,
other operators (`<`, `>`, `was`, `changed`), and functions other than `currentUser()`.

## Write switches

| Action | Switch | Default |
|---|---|---|
| Comment add | none | on |
| Status change | none | on |
| Create issue | `ALLOW_CREATE` | off |
| Assignee change (also in create) | `ALLOW_ASSIGNEE_CHANGE` | off |
| Priority change (also in create) | `ALLOW_PRIORITY_CHANGE` | off |
| Title change | `ALLOW_TITLE_CHANGE` | off |
| Label change | `ALLOW_LABEL_CHANGE` | off. When on, still 400: Redmine has no labels. |

A request that has a disabled change is refused as a whole. The proxy sends nothing to Redmine. Other fields in
`PUT /issue/{key}` return 400.

## Errors

The body is `{"errorMessages": ["..."], "errors": {}}`.

| Status | Cause |
|---|---|
| 400 | Bad path, bad body, unsupported JQL, unknown value, Redmine validation error (422), unsupported change |
| 401 | No Bearer token, or Redmine rejected the key |
| 403 | Host not allowed, private address, disabled switch, or Redmine denied access |
| 404 | Unknown endpoint, issue not found, wrong project prefix, saved filter |
| 502 | Redmine not reachable, not JSON, redirect to another host, or an unexpected Redmine status |
| 500 | Internal error. The body has no detail. |

A JQL error has the text `Error in the JQL query: <reason>` in `errorMessages` and `{"jql": "<reason>"}` in `errors`.
A quote that a client escapes (`\"AI\"`) is read as a quote.

## Cache

| Item | Rule |
|---|---|
| Cached, group `lookups` (TTL 300 s) | `GET /projects.json`, `/issue_statuses.json`, `/enumerations/issue_priorities.json`, `/trackers.json`, `/projects/{id}/versions.json` |
| Cached, group `users` (TTL 120 s) | `GET /users/current.json`, `/projects/{id}/memberships.json` |
| Not cached | Issues, search results, comments, transitions (`allowed_statuses`), attachments, `GET /versions/{id}.json` |
| Key | (Redmine base URL, SHA-256 of the API key, group, name). The raw key is not stored. |
| Limit | `CACHE_MAX_ENTRIES` (500). The oldest entry is removed first. |
| Invalidation | Each `POST` or `PUT` to Redmine clears all entries of that key and host, also when Redmine refuses the write. A load that started before the write does not store its result. |
| Single flight | Concurrent requests for the same missing entry share one Redmine call. An error is shared and is not cached. |
| Disabled | `CACHE_ENABLED=false`: no cache, no single flight. |
| Statistics | `GET /healthz`: `cache.enabled`, `cache.hits`, `cache.misses`, `cache.entries` |

## Limits of version 0.1

- Lookups are cached (see "Cache"). Without a cache, a search makes 3 to 5 Redmine calls (user, statuses, projects and the issue list). A `fixVersion` clause adds one call for each visible project.
- The address check resolves the host name before the call. DNS rebinding is not prevented.
- Not tested with a real Redmine. The fake Redmine in `tests/fake_redmine.py` is based on the Redmine REST
  API documentation.
