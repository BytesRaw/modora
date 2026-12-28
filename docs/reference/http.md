# HTTP API

A Modora server answers JSON-RPC-style calls to any public model method, REST requests on
every model, browser sessions, file transfers and WebSocket notifications. The examples use
`curl` against `http://localhost:8069`.

## Choosing the database

One server can serve several databases. Each request names its database with, in order of
precedence:

1. the `X-Modora-Database` header,
2. the `?db=` query parameter,
3. the `modora_db` cookie (set at login),
4. the database given to `modora run -d`, or the only database matching `dbfilter`.

A request to a database route that names no database while several are served gets `404`
with the message `No database selected`. `GET /web/database/list`
returns the databases a client may choose (when `list_db` is on).

## Authentication

| Client | How |
|---|---|
| Programs | `Authorization: Bearer <API key>`. No CSRF token needed. |
| Browsers | The `modora_session` cookie set by `/web/session/login`. Unsafe methods (`POST`, `PATCH`, `DELETE` …) must send the `X-CSRF-Token` header with the session's `csrf_token`. |
| Anonymous | Routes with `auth="public"` run as the public user. |

API keys belong to a user and act with that user's rights. Create one with
`sys.api_key.generate(name)`, which returns the key once (only its hash is stored):

```bash
curl -s http://localhost:8069/rpc/sys.api_key/generate \
  -H "Authorization: Bearer $MODORA_API_KEY" -H "Content-Type: application/json" \
  -d '{"args": ["backup script"]}'
```

```json
"modora_Y1c3X…"
```

Keys can have an expiry date and be deactivated; users manage their own keys and
administrators all of them. A key can be narrowed down: `scope="read"` makes it read-only
(RPC methods that only read, `GET` on the REST API; anything else answers 403 "This API key
may only read."), and `allowed_models` (comma-separated) lists the models it may use through
RPC and REST:

```bash
curl -s http://localhost:8069/rpc/sys.api_key/generate \
  -H "Authorization: Bearer $MODORA_API_KEY" -H "Content-Type: application/json" \
  -d '{"args": ["dashboard"], "kwargs": {"scope": "read", "allowed_models": "shop.order"}}'
```

A route of your own that writes is refused to read-only keys when called with an unsafe
method, unless its handler is marked `@api_scoped` and calls
`modora.http.check_api_scope(model, write=…)` itself.

### Sessions

| Endpoint | Body | Result |
|---|---|---|
| `POST /web/session/login` | `{"login": "...", "password": "..."}` | The session info; sets the `modora_session` and `modora_db` cookies (HttpOnly, SameSite=Lax, Secure over HTTPS). Wrong credentials: 401. |
| `GET /web/session/info` | | The session info. |
| `POST /web/session/companies` | `{company_ids}` | Choose the session's companies among the user's (the first is the current one); returns the session info. |
| `POST /web/session/logout` | | `true`; ends the session. |
| `POST /web/session/totp` | `{"ticket": "...", "code": "123456"}` | The second step when the user has two-factor sign-in: `login` answered `{"second_factor": "totp", "ticket": ...}` instead of the session info. |
| `POST /web/session/reset` | `{"login": "..."}` | `{"sent": true}`; emails a reset link to the user with that login or email, if any. |
| `POST /web/session/token` | `{"token": "..."}` | What an invitation or reset link is for (`purpose`, `login`, `name`); 404 when expired or used. |
| `POST /web/session/password` | `{"token": "...", "password": "..."}` | Sets the password through the link (once); `{"login": ...}`. |
| `POST /web/session/passkey/challenge`, `POST /web/session/passkey` | `{"ticket", "credential"}` | Sign in with a passkey (WebAuthn): the options for `navigator.credentials.get()`, then its answer. |
| `POST /web/session/passkey/new`, `POST /web/session/passkey/register` | `{"ticket", "name", "credential"}` | Add a passkey to the signed-in user. |
| `GET /web/session/providers` | | The OpenID Connect providers (`id`, `name`). `GET /auth/oidc/<id>/start` signs in through one. |

Failed sign-ins are counted per login and per address: after five failures for a login (thirty
for an address) within 15 minutes, attempts answer 429 with `Retry-After` for a minute, then
twice as long after each further failure (one hour at most).

The session info holds the user (`uid`, `name`, `login`, `lang`, `tz`, `is_admin`), the
companies, the `csrf_token`, the installed `modules`, the server version and the web client
`assets`. Sessions last seven days after their last use.

```bash
curl -s -c cookies.txt http://localhost:8069/web/session/login \
  -H "Content-Type: application/json" -d '{"login": "admin", "password": "admin"}'
```

## RPC: calling model methods

`POST /rpc/<model>/<method>` calls a public method of a model. The body is a JSON object with
optional keys:

| Key | Meaning |
|---|---|
| `ids` | The records the method runs on (`env[model].browse(ids)`). Omit for model-level methods such as `search_read` or `create`. |
| `args` | Positional arguments. |
| `kwargs` | Keyword arguments. |
| `context` | Context keys merged into the user's (`lang`, `tz`, `allowed_company_ids` among the user's companies, `default_<field>` …). |

The response is the method's result as JSON; recordsets are sent as lists of ids.

```bash
API="Authorization: Bearer $MODORA_API_KEY"
JSON="Content-Type: application/json"

# search and read in one call
curl -s http://localhost:8069/rpc/contact.contact/search_read -H "$API" -H "$JSON" \
  -d '{"kwargs": {"domain": [["is_company", "=", true]], "fields": ["name", "email"], "limit": 5}}'

# create: a dict or a list of dicts; returns the new ids
curl -s http://localhost:8069/rpc/contact.contact/create -H "$API" -H "$JSON" \
  -d '{"args": [{"name": "Acme Corp", "is_company": true}]}'

# write on records
curl -s http://localhost:8069/rpc/contact.contact/write -H "$API" -H "$JSON" \
  -d '{"ids": [42], "args": [{"phone": "+1 555 0100"}]}'

# a business method, in French
curl -s http://localhost:8069/rpc/shop.order/action_confirm -H "$API" -H "$JSON" \
  -d '{"ids": [7], "context": {"lang": "fr_FR"}}'
```

### Several reads in one request

`POST /rpc` takes a list of calls and answers with a list in the same order. It costs the server
much less than as many requests, because they share the sign-in, the transaction and what they
read:

```bash
curl -s http://localhost:8069/rpc -H "$API" -H "$JSON" -d '{"calls": [
  {"model": "contact.contact", "method": "search_count"},
  {"model": "contact.contact", "method": "read", "ids": [42], "args": [["name"]]}]}'
# [{"result": 128}, {"result": [{"id": 42, "name": "Acme Corp"}]}]
```

Only methods that read may be called this way (those marked `@api.readonly`, `name_search`,
`default_get`, `get_views` and the like), at most 50 in a request. They run one after the other. A
call that is refused has `{"error": {"type", "message", "status"}}` in its place and the others are
answered; the status of the response is then still 200. In the web client,
`call(model, method, {together: true})` does this for the calls of one moment.

Methods useful to clients:

| Method | Use |
|---|---|
| `search_read(domain, fields, offset, limit, order)` | Search and read in one call. |
| `search(domain, offset, limit, order)`, `search_count(domain)` | Ids, or a count. |
| `read(fields)` | Values of the `ids`. |
| `create(vals)`, `write(vals)`, `unlink()` | Change records. |
| `read_group(domain, groupby, aggregates)` | Aggregates ([ORM guide](../guide/orm.md#grouping)). |
| `name_search(name, domain, operator, limit)` | `[[id, display_name], …]` of the records whose name matches, for autocompletion. |
| `fields_get()` | Field descriptions: types, labels, selections, relations. |
| `default_get(fields)` | Default values for a new record. |

Values use the `read()` format: Many2one as an id (or `false`), x2many as a list of ids,
dates as `"YYYY-MM-DD"`, datetimes as `"YYYY-MM-DDTHH:MM:SS"` in UTC. Groups by day, week, month,
quarter or year, and datetimes that a domain compares with a day, go by the time zone of the user
([days and time zones](../guide/orm.md#days-and-time-zones)). Writes accept the same
values, and x2many **commands** as JSON lists: `[["create", 0, {...}]]`,
`[["link", 7]]`, `[["set", 0, [1, 2]]]` ([commands](../guide/orm.md#creating-reading-writing-deleting)).

Methods starting with `_`, methods marked `@api.private`, and attributes that are not
methods are never callable. The user's access rules apply to everything the method does.

## REST

| Request | Effect |
|---|---|
| `GET /api/v1/<model>` | Search. Query parameters: `domain` (JSON), `fields` (comma-separated), `limit` (default 80, at most 1000), `offset`, `order`. Returns `{"records", "count", "limit", "offset"}`. |
| `POST /api/v1/<model>` | Create from a JSON object (or a list of objects). Returns `201` and the created record(s). |
| `GET /api/v1/<model>/<id>` | Read one record (`fields`). |
| `PATCH /api/v1/<model>/<id>` | Write the JSON object's values. |
| `DELETE /api/v1/<model>/<id>` | Delete. Returns `204`. |
| `GET /api/v1/openapi.json` | The OpenAPI 3.1 document of every model of the database. |

```bash
curl -s "http://localhost:8069/api/v1/contact.contact?domain=%5B%5B%22is_company%22%2C%22%3D%22%2Ctrue%5D%5D&fields=name,email&limit=10" \
  -H "Authorization: Bearer $MODORA_API_KEY"
```

Reading, creating or changing one record answers with its version in the `ETag` header. Send
it back as `If-Match` with `PATCH` or `DELETE`, and nothing is overwritten that somebody else
changed in between: the answer is then `412`, and the client reads the record again. Without
`If-Match` the last write wins.

```bash
curl -s -X PATCH http://localhost:8069/api/v1/contact.contact/3 \
  -H "Authorization: Bearer $MODORA_API_KEY" -H "Content-Type: application/json" \
  -H 'If-Match: "5f0c9d2be1a74c3388f1"' -d '{"phone": "+33 1 23 45 67 89"}'
```

A search returns:

```json
{"records": [{"id": 3, "name": "Acme Corp", "email": "info@acme.example"}], "count": 1, "limit": 10, "offset": 0}
```

The OpenAPI document follows the modules installed in the database, so code generators and
API tools see the fields your modules add.

## Files

| Request | Effect |
|---|---|
| `GET /web/content/<attachment id>` | An attachment's content (`?download=1` to save it). |
| `GET /web/content/<model>/<id>/<field>` | A record's binary field (`?filename=`, `?download=1`). |
| `POST /web/upload` | Multipart upload: one or more `file` fields, optionally `res_model` and `res_id` to attach them to a record. Returns the created attachments. |

Downloads need read access to the attachment's record (unless the attachment is `public`),
support `Range` requests, and send the checksum as `ETag`. HTML, SVG and XML files are always
sent as downloads.

```bash
curl -s http://localhost:8069/web/upload -H "Authorization: Bearer $MODORA_API_KEY" \
  -F file=@contract.pdf -F res_model=contact.contact -F res_id=42
```

## Reports and exports

| Request | Effect |
|---|---|
| `GET /report/pdf/<report>/<ids>` | A report as PDF: `/report/pdf/shop.report_order/7,8`. `?download=1` to save it. |
| `GET /report/html/<report>/<ids>` | The same as HTML. |
| `POST /web/export/csv`, `POST /web/export/xlsx` | Export: `{"model", "fields", "headers", "ids" or "domain"}`. |

Reports render as the user: without read access to a record the answer is `403`.

## WebSocket

`/websocket` pushes [bus](../guide/services.md#notifications-to-browsers) messages. Browsers
authenticate with the session cookie (and must come from the server's own origin); programs
send `Authorization: Bearer <API key>`. The database is chosen as for HTTP requests.

Frames are JSON. The client subscribes to channels, optionally from the last message id it
saw, and receives messages:

```json
{"subscribe": ["user:2", "broadcast"], "last": 1041}
```

```json
{"event": "subscribed", "channels": ["user:2", "broadcast"], "last": 1041}
{"event": "messages", "messages": [{"id": 1042, "channel": "user:2", "type": "notification", "payload": {"title": "Export ready"}}]}
```

A page adds `"open": ["record:contact.contact:42"], "client": "<name of the page>"` when it opens a
record: the others who follow it receive `record/presence`. Only sessions can do this, for records
their user may read.

`{"presence": "online"}` (or `"away"`), sent again at least every minute or two, shows the user as
online to others. With `"looking": false` the user is in another window: their devices are told of
news at once.

With `last`, the messages after that id that are still kept (an hour) come first, so a client
that reconnects misses nothing. A connection that is refused opens first and is then closed, so that
a page can read why. Close codes: `4401` not authenticated, `4403` forbidden,
`4404` no database, `4400` malformed frame, `1013` every database connection is in use (connect
again in a moment). Clients that cannot use WebSockets poll with
`POST /rpc/sys.bus/poll` and `{"args": [channels, last]}`.

## Other endpoints

| Request | Effect |
|---|---|
| `GET /web/health` | `{"status": "ok", "version": "…"}` while the process answers, without touching a database: to restart it when it does not (liveness). |
| `GET /web/database/host?domain=…` | `200` when the host name has a database here (`modora host add`), else `404`: for proxies that get certificates when they are first needed. |
| `GET /web/ready` | `{"status": "ok"}` when the database (chosen as for any request) can be used; `503` with the reason when it cannot be reached or waits for `modora module upgrade` (readiness). |
| `GET /web/database/list` | The databases a client may choose (`list_db` option). |
| `GET /web` | The web client. `/` redirects to it. |
| `GET /agenda/feed/<secret>.ics` | A user's events as a calendar file (`agenda` module); the address is the only key. |
| `GET /web/static/<module>/<path>` | Files of an installed module's `static/` folder. |

Modules add their own routes with [controllers](../guide/modules.md#controllers).

## Metrics

With the option `metrics_token`, `GET /web/metrics` answers in the Prometheus text format to
requests with `Authorization: Bearer <token>`. Without the option it is a `404`. The numbers of all
worker processes of a `modora run` are added up; those of a process that was replaced still count.

| Metric | Labels | What it says |
|---|---|---|
| `modora_http_requests_total` | `method`, `route`, `status` | Requests answered. `route` is the pattern of the route (`/rpc/{model}/{method}`), empty when no route matched. |
| `modora_http_request_seconds` | `route` | Histogram of their times, waiting for a free thread included. |
| `modora_http_queries_total` | `route` | Database queries of the requests: divided by the requests, the queries per request. |
| `modora_db_connections`, `modora_db_connections_limit` | | Database connections in use, and how many the pools may open. |
| `modora_db_connection_waits_total`, `modora_db_connection_wait_seconds_total`, `modora_db_connection_refused_total` | | How often every connection was in use when one was needed, the time waited, and how often none became free (`503`). |
| `modora_live_connections` | | Open connections to `/websocket`. |
| `modora_jobs` | `queue`, `state` | Jobs `waiting` (due), `scheduled` for later, `running` and `failed`, read from the databases served. Every server of a database shows the same jobs: take the largest, not the sum. |
| `modora_process_memory_bytes`, `modora_process_cpu_seconds_total` | `pid` | Resident memory and CPU time of each worker process (Linux). |

No label holds anything of a record, a user or a database. Requests to `/web/metrics` are not
counted.

## Errors

Errors are JSON objects with the error's type, message and status:

```json
{"error": {"type": "ValidationError", "message": "A book cannot have negative pages.", "status": 422}}
```

| Status | Cause |
|---|---|
| 400 | `UserError`, a malformed request, unknown fields or a malformed domain |
| 401 | No valid session or API key |
| 403 | `AccessError`, or a missing CSRF token |
| 409 | `ConflictError`: somebody changed the record since the version given to `save`; `data` holds `user` and `values` |
| 404 | `MissingError`, an unknown model or a method that is not public |
| 409 | A database integrity error (a foreign key or unique constraint) |
| 413 | A body larger than `max_request_size` |
| 422 | `ValidationError` |
| 500 | An unexpected error: logged on the server; the client gets no details unless the server runs with `--dev debug` |

A request that fails on a concurrent update (a serialization failure or a lock timeout) is run
again by the server, up to five times, before an error is returned.
