# Orca Jira provider: observed API calls

Date: 2026-11-30
Method: A mock HTTP server on `127.0.0.1:8099` logged each request from Orca. Orca used the mode
"Self-hosted" with a personal access token. The mock script is `2026-11-30-orca-jira-mock-server.py`.

## Connection

- Orca sends `Authorization: Bearer <token>` and `User-Agent: Orca`.
- Orca accepts a plain `http://` URL and a local address.
- The API version is v2: `/rest/api/2/`.

## Calls observed

| Method | Path | Note |
|---|---|---|
| GET | `/rest/api/2/myself` | Connect check. Needs `displayName`. |
| GET | `/rest/api/2/project` | Project list |
| GET | `/rest/api/2/field` | Field list (Sprint, Story points) |
| GET | `/rest/api/2/priority` | Priority list |
| POST | `/rest/api/2/search` | Body: `jql`, `maxResults`, `fields` |
| GET | `/rest/api/2/issue/{key}?fields=...&expand=renderedFields` | Issue detail |
| GET | `/rest/api/2/issue/{key}/comment?orderBy=created&expand=renderedBody` | Comments |
| POST | `/rest/api/2/issue/{key}/comment` | Body: `{"body": text}` |
| GET | `/rest/api/2/issue/{key}/transitions?expand=transitions.fields` | Status menu |
| POST | `/rest/api/2/issue/{key}/transitions` | Body: `{"transition":{"id":...}}` |
| GET | `/rest/api/2/issue/createmeta/{projectId}/issuetypes` | Issue types |
| GET | `/rest/api/2/issue/createmeta/{projectId}/issuetypes/{typeId}` | Create fields |
| POST | `/rest/api/2/issue` | Body: `fields.project.id`, `issuetype.id`, `summary`, `description` |
| GET | `/rest/agile/1.0/board?projectKeyOrId=...&maxResults=2` | Empty list is accepted |
| GET | `/rest/api/2/user/assignable/search?issueKey={key}&maxResults=50` | Assignee list |
| PUT | `/rest/api/2/issue/{key}/assignee` | Body: `{"name":"<user name>"}` |
| PUT | `/rest/api/2/issue/{key}` | Body: `{"fields":{"priority":{"id":"2"}}}` |
| GET | `/rest/api/2/filter/favourite?expand=jql` | Empty list is accepted |

## JQL patterns observed

- `assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC`
- `reporter = currentUser() AND statusCategory != Done ORDER BY updated DESC`
- `statusCategory != Done ORDER BY updated DESC`
- `assignee = currentUser() AND statusCategory = Done ORDER BY updated DESC`
- `text ~ "test*"`
- `key = TEST-1`
- `statusCategory != Done AND sprint in openSprints() ORDER BY updated DESC` (Current sprint toggle)
- `statusCategory != Done AND status in ("In Progress", "To Do") ORDER BY updated DESC` (status filter)

## Fields requested in search

`summary, project, issuetype, status, assignee, reporter, priority, labels, created, updated, parent,
timeoriginalestimate, timeestimate, customfield_10020 (Sprint), customfield_10016 (Story points)`.
Issue detail adds `description` and `attachment`.

## Not verified

- Label change (`PUT /issue/{key}` with labels) and title change: no request was logged.
- Clear assignee: the body is not known. Expected `{"name":null}`.
- Saved filters (`filter/{id}` or `filter/search`), Board view with data (agile sprint and board issue calls).
- The project filter JQL (for example `project = DEMO`).
- The CLI commands `orca jira ...`: not run against the mock.
- Behavior with a Redmine back end: not tested.
