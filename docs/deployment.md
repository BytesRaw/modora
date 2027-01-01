# Deployment

A production Modora runs on PostgreSQL behind a reverse proxy that terminates HTTPS. It
needs no other service: jobs, scheduled actions, notifications and sessions live in the
database.

```text
 browsers, API clients ──HTTPS──► reverse proxy ──HTTP──► modora run --workers N ──┐
                                   (TLS, /websocket)       modora jobs ─────────────┼──► PostgreSQL
                                                                                     └──► file store (data_dir)
```

This page installs Modora in a Python environment, as a service of the system. To run it in
containers instead, see [Docker](docker.md): the configuration and sizing advice below applies
to both.

## Requirements

* Linux, macOS or Windows with Python 3.13 or later.
* PostgreSQL 14 or later. SQLite suits development, tests and small single-server installs
  (one writer at a time).
* Disk space for the file store (attachments, report images), outside the application folder.

## Install

Create an environment for the application and install Modora with the PostgreSQL driver and
your modules' distributions:

```bash
uv init --no-workspace /opt/acme && cd /opt/acme
uv add "modora[postgresql]" modora-acme-library
```

or with pip in a virtual environment: `pip install "modora[postgresql]" modora-acme-library`.

The `postgresql` extra installs psycopg's precompiled C driver. Without it psycopg needs the
system's `libpq`. Modules from a source folder instead of a package work with `addons_path`,
but packages pin versions and deploy like any other dependency.

## Database

Create a PostgreSQL role for Modora. With `CREATEDB` it can create the databases itself;
otherwise create them beforehand, owned by that role:

```sql
CREATE ROLE modora LOGIN PASSWORD 'a long random password' CREATEDB;
```

Then initialize the database with the modules you use:

```bash
modora db init postgresql://modora:…@localhost:5432/acme -i library --without-demo
```

`db init` creates the database when needed, installs `base` and the modules, and prints a
random password for the `admin` user (or uses `--admin-password` /
`MODORA_ADMIN_PASSWORD`). Sign in once and change it.

## Configuration

Put the settings in a file readable only by the service's user, and point the service at it
with `MODORA_CONFIG` or `--config`:

```ini
# /etc/modora/acme.conf
[modora]
db_url = postgresql://modora:a-long-random-password@localhost:5432/acme
data_dir = /var/lib/modora
http_host = 127.0.0.1
http_port = 8069
workers = 4
proxy_mode = true
list_db = false
dbfilter = ^acme$
log_level = info
```

* `http_host = 127.0.0.1`: only the reverse proxy reaches the server.
* `proxy_mode = true`: trust the proxy's `X-Forwarded-*` headers, so the server knows the
  client's address and that the connection is HTTPS (session cookies are then `Secure`).
  Enable it only behind a proxy that sets these headers.
* `list_db = false` and a strict `dbfilter`: the server never lists databases, and serves
  only the ones you mean to. To serve several databases, see
  [Several databases and host names](#several-databases-and-host-names).
* `data_dir`: the file store (`<data_dir>/filestore/<database>/`) and other runtime files.
  It must be writable by the service and shared by every server process of the database.

With more than one web server, see [Several servers](#several-servers).

[Every option](reference/cli.md#configuration) can also be set with a `MODORA_<NAME>`
environment variable.

## Several databases and host names

One server can serve many databases of the same PostgreSQL server, each at addresses of its own. Say
which host name shows which database:

```bash
modora host add acme.example.com acme          # the first name is the one used in links
modora host add www.acme.example.com acme
modora host add shop.example.org globex
modora host list
modora host remove www.acme.example.com
```

* Running servers follow within seconds, without a restart. The list is kept in the database of
  `db_url`, so every web server with the same configuration has it.
* A host shows its database and no other: the `X-Modora-Database` header, `?db=` and the cookie
  cannot choose another one.
* **Once one name is listed, the names that are not get a 404** that says nothing about your databases,
  so list all of them. Checks of a load balancer (`/web/health`, `/web/ready`) work at any address.
* The main name is written to the database's *Web address* (`web.base_url`), which links in emails and
  passkeys use, unless somebody chose another address there. `--main` changes it. Passkeys work at the
  main name only.
* Dropping a database with `modora db drop` removes its names.

When databases are named like their hosts, no list is needed: `dbfilter = ^%d$` serves
`acme.example.com` from the database `acme`, and `^%h$` from one called `acme.example.com`. Both ways
work together: a listed name wins over the filter.

**Certificates for new names.** A proxy that gets certificates when they are first needed must ask
whether a name is yours, or strangers make it ask for theirs. `GET /web/database/host?domain=<name>` answers 200
for listed names (and those `%h` finds) and 404 for others. With Caddy:

```text
{
    on_demand_tls {
        ask http://127.0.0.1:8069/web/database/host
    }
}

https:// {
    tls {
        on_demand
    }
    reverse_proxy 127.0.0.1:8069
}
```

Names found by `^%d$` are not confirmed, since only their first part is looked at: use a certificate
for `*.example.com`, or list them.

## Processes

### HTTP workers

`modora run` serves HTTP with Granian. `workers` sets the number of processes; start with
one per CPU core and measure. Each process handles requests in a thread pool, and a worker
that dies (killed when memory runs out, for example) is replaced while the others keep
serving. Each process keeps a pool of database connections, so check PostgreSQL's
`max_connections` when adding workers.

### Job workers

Jobs (emails, reports, anything queued with `with_delay()`) and scheduled actions need at
least one job worker. Run them as their own service:

```bash
modora jobs --concurrency 4
```

or as threads of the web server with `job_workers = 2` (fine for small installs). Workers
claim jobs with `SELECT … FOR UPDATE SKIP LOCKED`, so any number of them, on any number of
machines, can share a database; each scheduled action still runs once per interval.
`--queue mail` limits a worker to some queues, for instance to give email its own worker.

**With several databases**, one `modora jobs` serves them all: the configured database, those with a
[host name](#several-databases-and-host-names), and those that match a `dbfilter` you set. With the
default `dbfilter`, which matches every database of the server, the others are left out, so a copy of
last month's data does not send its emails again. `modora jobs -d acme` serves that one alone. New
and dropped databases are noticed within half a minute.

They take turns of five seconds at most, and with two threads or more one is kept for databases that
have nothing running, so a full queue does not hold up the others. A database without work is
unloaded after `db_idle` minutes (15), or at once when only scheduled actions ran. Measured with 50
databases on one server (4 threads, the usual apps): a job waits 1.3 to 1.9 seconds behind a queue of
300 in another database, loading its own database included; a round of hourly actions takes 75
seconds; and the process takes 380 MB at most, about 0.9 MB of it for each database without work.

### As a service

`modora service` runs the web server and the job workers as services of the system: systemd on
Linux, launchd on macOS, Windows services. They start with the machine and again when they fail.

```bash
sudo /opt/acme/.venv/bin/modora -c /etc/modora/acme.conf service install --name acme
```

installs and starts two services, `modora-acme` and `modora-acme-jobs` (without `--name`:
`modora` and `modora-jobs`). `--print` shows what would be written and changes nothing; `--jobs N`
sets the job worker threads (2; `--jobs 0`, or `job_workers` in the configuration, leaves that
service out). Everything else comes from the configuration file: settings in `MODORA_*` variables of
your terminal are not part of the services. Run `install` again for a changed option, `restart` after a
change of the configuration or an upgrade.

```bash
modora service status --name acme      # exit status 3 when one does not run
sudo modora service restart --name acme
modora service logs --name acme -f
sudo modora service uninstall --name acme
```

**The account.** Services never run as root.

| System | Account | Logs |
|---|---|---|
| Linux | `modora`, made when it is missing, or `--run-as` | the journal |
| macOS | who runs `sudo`, or `--run-as` | `/Library/Logs/Modora/<service>.log` |
| Windows | one of its own for each service, `NT SERVICE\<service>`, which is given just the files it needs | `<data_dir>\logs\<service>.log`, at most 60 MB |

On Linux and macOS it has to be able to read the environment, the Python below it, the configuration
and the addons, and to write `data_dir` (which is made for it when missing). `install` checks that
first and says what is wrong. Python in a home folder is the usual obstacle; with uv, install it
elsewhere: `sudo UV_PYTHON_INSTALL_DIR=/opt/python uv sync`. On Windows, use a terminal opened with
*Run as administrator*.

**Without sudo**, on Linux and macOS, the services belong to you and run as you: good for a trial or a
server where you have no other rights. On Linux they also run while you are signed out, if the system
allows it (`loginctl enable-linger`); on macOS only while you are signed in.

A service that you wrote yourself is never changed or removed: choose another `--name`.

## Production configuration

### How many servers

Measured with the workload of [the benchmarks](benchmarks.md): people in an ERP, a CRM and a chat at
the same time, each with a page open and an action every ten seconds. On a shared virtual server
with AMD EPYC processors, **100 people keep about 1.0 processor (vCPU) of the web servers and
0.5 of PostgreSQL busy**.

What people notice is not the average but the busy moments. With the processors 40% busy on average
nearly all targets were met (95% of the lists within 0.25 s and of the records within 0.45 s); at 65%
one or two of fifteen were missed, at 80% more than half. So plan for **45% at most**:

| People at work at the same time | Web servers together | PostgreSQL |
|---:|---:|---:|
| 25 | 1–2 vCPU, all on one server | |
| 100 | 4 vCPU, all on one server | |
| 250 | 6 vCPU (2 servers with 4) | 3–4 vCPU |
| 500 | 12 vCPU (2 with 8, or 3 with 4) | 6 vCPU |

The rows above 160 people are calculated from smaller runs, not measured. Then correct them with
your own numbers:

* **People at the same time**, not accounts: the most who work in the same few minutes.
* **Actions**: twice as many actions need nearly twice the processors. Imports, large reports and
  Ora come on top; give [job workers](#job-workers) a server of their own when they are many.
* **Processors differ** by a factor of two and more. Play the workload against your own servers:
  `tools/bench/load.py run --url https://… --people 100` says which targets are met. It needs a
  database made by `load.py prepare`: never use one with real data.
* **Memory**: a web worker used 170 to 180 MB and did not grow in an hour of work. Count 250 MB for
  each and 500 MB for the system; 4 GB is plenty for 4 workers. Give PostgreSQL enough to keep the
  tables in daily use in memory, 8 GB to start with.
* **One server more** than the load needs lets you stop one while people work
  ([Several servers](#several-servers)).

Watch the CPU of the servers and the 95th percentile of `modora_http_request_seconds`
([Metrics](#metrics)). When the web servers are busy, add one; they share nothing but PostgreSQL. When
PostgreSQL is busy, give it more processors, and look for slow queries first.

### HTTP workers and memory

Each HTTP worker is a process with its own copy of the loaded code and of the registry of
every database it has served. Python code holds one CPU core at a time per process, so the
number of workers sets how many requests compute at once; the threads of a worker mostly
wait on the database.

* Start with `workers` = the number of CPU cores of the machine, minus what PostgreSQL and
  the job workers need when they run on it.
* Measure the memory of the processes under a typical load (`ps -o rss`, `systemctl status`,
  `docker stats`) and keep a margin: imports and reports allocate while they run.
* A worker that dies is replaced, but the requests it was serving fail. If workers are
  killed for lack of memory, run fewer or give the machine more.

### Database connections

Each process keeps a connection pool per database it serves: up to `db_pool_size` connections
(10) that stay open once they were needed, and `db_pool_overflow` more under load (5) that are
closed after use. Opening one costs PostgreSQL about as much CPU as an average request, so let the first
number cover the usual load; lower it on a server with many databases. A request uses one connection while it
works, a job worker thread one while it runs a job, and each process one to listen for
notifications (new jobs, browser notifications). While a request or job waits for a mail server, a
webhook, a sign-in provider or an AI provider it holds none. At most:

```text
connections = databases × (HTTP workers + job worker processes) × (db_pool_size + db_pool_overflow)
```

`modora jobs --concurrency N` raises its own limit to `N + 2` when that is more. With several web
servers, count the workers of all of them.

A job worker process for several databases needs far fewer: one connection to each database, to hear
of new jobs, and up to two for each thread (56 for 50 databases and 4 threads). Web workers unload
a database that nobody asked for in `db_idle` minutes and has no page open of, connections included.

A request that finds every connection in use waits `db_pool_timeout` seconds (3) and is then
answered `503` with `Retry-After`, so a server with too much to do says so instead of keeping
everybody waiting. When `modora_db_connection_refused_total` ([metrics](#metrics)) grows, first
look for slow queries; a larger pool helps only when PostgreSQL still has free CPU.

Keep PostgreSQL's `max_connections` above that number, with room for maintenance and backup
sessions. Two web workers and a job process on one database stay under 50; PostgreSQL's
default of 100 suffices for most single-server installs.

A connection pooler in front of PostgreSQL (PgBouncer) must use **session** pooling:
notifications use `LISTEN`, and psycopg prepares frequent statements on its connection.

### PostgreSQL

The default PostgreSQL settings suit a small machine. On a server dedicated to it, a starting
point (`postgresql.conf`, or `postgres -c name=value` in a container):

| Setting | Starting point | Why |
|---|---|---|
| `shared_buffers` | 25% of RAM | PostgreSQL's own cache. |
| `effective_cache_size` | 50–75% of RAM | What the planner may count on from the OS cache. |
| `work_mem` | 16–64 MB | Per sort or hash, per query: large lists, group-bys and imports. |
| `maintenance_work_mem` | 256 MB–1 GB | Index builds during installs and upgrades, vacuum. |
| `random_page_cost` | 1.1 on SSDs | Index scans cost little more than sequential reads there. |
| `max_wal_size` | 2–4 GB | Fewer checkpoints during large imports and upgrades. |
| `max_connections` | see above | |

Keep autovacuum on (the default). The `pg_stat_statements` extension shows which statements
take the time if a database becomes slow.

### Requests and timeouts

* `max_request_size` (default 128 MB) limits uploads and imports; set the proxy's limit
  (`client_max_body_size` for nginx) to the same value.
* Long requests (large exports, reports of many records, imports) can take minutes: the
  proxy's read timeout must allow them (`proxy_read_timeout 300s` above). Slow work that users
  need not wait for belongs in jobs.
* WebSocket connections stay open: give `/websocket` a long timeout at the proxy.

### Logs

Modora logs to standard error (`log_level`: `info` in production, `debug` for a
diagnosis, which also logs every request). systemd's journal and Docker collect it; forward
it from there to your log system. Each line reads
`<time> <pid> <LEVEL> <logger> <database> uid=<user>: <message>` (`-` outside a request).
Worth watching:

* `ERROR`: unexpected failures with their traceback (requests answered 500, failed jobs). These
  and the browsers' errors are also in Settings › Errors of the database they happened in, for 30
  days ([more](guide/shaping.md#when-something-goes-wrong));
* `modora.http` at `INFO`: requests the server refused (`POST /rpc/…: 422 ValidationError: …`),
  and at `WARNING` requests slower than `log_slow_ms` (2000 ms; 0 turns it off);
* `modora.client` at `WARNING`: errors of signed-in users' browsers (uncaught exceptions,
  failed renders), sent to `POST /web/client/error`.

```bash
journalctl -u modora --since "1 hour ago" -p warning     # warnings and errors only
journalctl -u modora --since today | grep -E "ERROR|WARNING|modora.http .*: [45][0-9][0-9]"
```

### Metrics

Set `metrics_token` to a long random value and let Prometheus, or any collector that reads its
text format, ask each server for [`/web/metrics`](reference/http.md#metrics):

```yaml
scrape_configs:
  - job_name: modora
    metrics_path: /web/metrics
    authorization: { credentials_file: /etc/prometheus/modora-token }
    static_configs: [{ targets: ["10.0.0.11:8069", "10.0.0.12:8069"] }]
```

Ask the servers themselves, not the proxy, which would pick one of them, and close the path at the
proxy: `location = /web/metrics { return 404; }`. Worth an alert: the share of requests with a
status of 500 or more, the 95th percentile of `modora_http_request_seconds`,
`modora_db_connection_refused_total`, jobs `waiting` that keep growing, jobs `failed`, and memory
that only goes up.

### Secrets

The configuration file holds the database password: make it readable by the service's user
only (`chmod 600`), or set `MODORA_DB_URL` from the service manager's secret store. Never
commit it to a module's repository. Each database's email password lives in its system
parameters; restrict Settings › Technical to administrators.

### Scripts

`allow_scripts = true` lets members of the group *Write scripts* write Python in the web client
that runs on the server (see [Shape Modora from the app](guide/shaping.md#scripts)). It is off by
default. Turn it on only when you would give those people access to the server itself: a script
can read and change every record of its database, and the checks on its code are no sandbox. An
administrator of a database can put anyone in that group (the audit log records it), so on a
server you run for others, leave it off. With the option off, scripts already stored do not run.
Set it for every process, web and job workers alike.

## Reverse proxy

The proxy terminates TLS, forwards requests and upgrades `/websocket` connections. With
nginx:

```nginx
upstream modora { server 127.0.0.1:8069; keepalive 32; }

server {
    listen 443 ssl;
    http2 on;
    server_name acme.example.com;
    ssl_certificate     /etc/letsencrypt/live/acme.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/acme.example.com/privkey.pem;

    client_max_body_size 128m;              # match max_request_size

    location / {
        proxy_pass http://modora;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }

    location /websocket {
        proxy_pass http://modora;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1h;
    }
}

server {
    listen 80;
    server_name acme.example.com;
    return 301 https://$host$request_uri;
}
```

The web client's files are served by Modora itself, precompressed (Brotli and gzip) and with
long cache lifetimes for hashed files, so the proxy needs no static file configuration.
**Private links in the proxy's log.** Customers and suppliers open their documents at `/link/<token>`, and
whoever has the address can open it. Modora's own log hides the token; a proxy writes the whole address
into its access log. Keep that log as safe as the documents, or leave these addresses out. With nginx, in
the `http` block and the `server` block:

```nginx
map $uri $keep_log { ~^/link/ 0; default 1; }
access_log /var/log/nginx/access.log combined if=$keep_log;
```

With Caddy, inside the site:

```text
@private path /link/*
log_skip @private
```

For health checks, `GET /web/health` answers while the process works, whatever the state of its
databases: use it to decide on a restart. `GET /web/ready` answers `503` while the database
cannot be reached or has not been upgraded: use it to decide whether to send requests.

Modora's pages cannot be shown in a frame of another site (`Content-Security-Policy:
frame-ancestors 'self'`), so that no page can trick a signed-in user into clicking there. To
embed Modora in a portal of yours, let the proxy replace that header with one naming the
portal's address.

## Email

Outgoing email is configured per database with system parameters, in Settings › Technical ›
System parameters or from the shell:

```python
config = env["sys.config"]
config.set_param("mail.transport", "smtp")
config.set_param("mail.smtp_host", "smtp.example.com")
config.set_param("mail.smtp_port", "587")
config.set_param("mail.smtp_encryption", "starttls")
config.set_param("mail.smtp_user", "acme@example.com")
config.set_param("mail.smtp_password", "…")
config.set_param("mail.default_from", "Acme <acme@example.com>")
env.cr.commit()
```

Emails are sent by job workers, so mail needs a running `modora jobs` (or `job_workers`).

## Notifications on devices

Users turn on notifications for a phone or a computer in their profile. There is nothing to set up,
but it needs:

* **https**. The push services are told the address of the server: the one in Settings
  (`web.base_url`), else the one where the first device was added (`mail.push_address`);
* a running **job worker**;
* a firewall that lets the job workers reach the push services of the browsers over https:
  `fcm.googleapis.com` (Chrome, Edge on Android, Opera), `*.push.services.mozilla.com` (Firefox),
  `*.push.apple.com` (Safari, iPhone) and `*.notify.windows.com` (Edge). Messages are encrypted for
  the device: the services do not see what they say.

The server signs with a key it makes itself (`mail.push_private_key`). It is in the database and its
backups. Do not change it: every device would have to be turned on again. **Take it out of a copy**
of the database that is used for tests (`DELETE FROM mail_device`), or the copy tells people's
phones too. A browser with a push service of its own needs its host in `mail.push_hosts`.

## Calls

Calls in Discuss go directly from browser to browser, so the server needs nothing for people in one
network. Between two networks (an office and a phone, say) the browsers often cannot reach each
other. They then need a **relay**: a TURN server with a public address that passes the encrypted sound and
pictures on, without being able to read them. Modora does not contain one. Run
[coturn](https://github.com/coturn/coturn), which most distributions package, or rent one. Calls
also need **https**: browsers give no microphone or camera to a page without it.

```ini
# /etc/turnserver.conf
listening-port=3478
tls-listening-port=5349
realm=relay.example.com
# passwords that end by themselves, made by Modora from the same secret
use-auth-secret
static-auth-secret=<openssl rand -hex 32>
fingerprint
cert=/etc/letsencrypt/live/relay.example.com/fullchain.pem
pkey=/etc/letsencrypt/live/relay.example.com/privkey.pem
min-port=49152
max-port=65535
# behind a NAT (most clouds): <public address>/<private address>
# external-ip=203.0.113.10/10.0.0.5

# nobody reaches your own network through the relay
no-tcp-relay
no-multicast-peers
denied-peer-ip=0.0.0.0-0.255.255.255
denied-peer-ip=10.0.0.0-10.255.255.255
denied-peer-ip=100.64.0.0-100.127.255.255
denied-peer-ip=127.0.0.0-127.255.255.255
denied-peer-ip=169.254.0.0-169.254.255.255
denied-peer-ip=172.16.0.0-172.31.255.255
denied-peer-ip=192.168.0.0-192.168.255.255
denied-peer-ip=::1
denied-peer-ip=fc00::-fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff
denied-peer-ip=fe80::-febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff
# with external-ip, the relay itself: two people may both come through it
# allowed-peer-ip=10.0.0.5

user-quota=24
total-quota=1200
no-cli
```

Open 3478 (UDP and TCP), 5349 (TCP) and the relay ports 49152–65535 (UDP) in the firewall. The user
that runs coturn must be able to read the certificate.

Where people you do not know can sign in (a public demo, a portal), let the relay join only its own
callers: replace the `denied-peer-ip` lines by the following ones, and limit the bandwidth with
`max-bps` and `bps-capacity` (bytes a second, of one connection and of all). Calls still connect,
with both people on the relay.

```ini
denied-peer-ip=0.0.0.0-255.255.255.255
denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff
# the address of the relay itself (behind a NAT: the private one)
allowed-peer-ip=203.0.113.10
```

coturn reads the certificate when it starts: restart it after a renewal.

Then, in **Settings > Discuss > Calls**:

* **Relay servers**: `turn:relay.example.com:3478, turns:relay.example.com:5349?transport=tcp`. The
  second one is for networks that let only TLS out.
* **Relay secret**: the `static-auth-secret`. Each page gets a name and password for six hours, so the
  secret never leaves the server. For a rented relay with a fixed account, enter its password here
  and its **user name** below. Everybody who can call then gets that password.
* **Always through the relay**: people in a call cannot see each other's network address. Every
  call then uses the relay's bandwidth.
* Save, then press **Check the saved settings**. Your browser calls itself through each relay and says
  that it *works*, *refuses the name or password*, *cannot be reached*, or *answers, but lets nothing
  through* (the relay ports are closed). Try it from a phone outside your network as well.

**Bandwidth.** Each person sends at most about 1.3 Mbit/s with one other person, about 1 Mbit/s with
three, and up to 2.5 Mbit/s more to each other person while sharing a screen. Through a relay that
counts twice, in and out: a call of two with pictures takes about 5 Mbit/s of it at most, one of
four about 8. Calls with sound alone need less than a tenth of that. The Modora server carries only the few
messages with which the browsers find each other. The addresses in them are erased when the call ends.

If a proxy or portal sets a `Permissions-Policy` header, it must allow `microphone`, `camera`
and `display-capture` for the site itself.

## Several servers

A second web server lets more people work at the same time, and lets the others go on when one of
them stops. Servers have nothing to tell each other: sessions, jobs, scheduled actions, live
messages and the counting of failed sign-ins go through PostgreSQL. Each server needs

* the **same code**: the same versions of Modora and of every module;
* the **same configuration**: `db_url`, `dbfilter` and the options of the file store;
* the **same files**: [a bucket](#files-in-a-bucket), or a `data_dir` on a network file system that
  all of them mount;
* a **clock** set by NTP;
* its share of PostgreSQL's connections ([Database connections](#database-connections)).

Job workers run on any of them or on servers of their own. The proxy may send each request to
another server: nothing has to stick. It should

* ask `GET /web/ready` of every server every few seconds, and send requests only to those that
  answer 200;
* try the next server when one refuses the connection, but never send a `POST` again that a server
  has already received.

Set `stop_delay` to a little more than twice the interval of these questions (5 seconds with one
every 2): a server that is told to stop says so at `/web/ready` and serves on for that long, so no
request reaches it when it closes. (In a systemd unit of your own, set `KillMode=mixed`, which leaves
stopping the worker processes to Modora; those of [`modora service`](#as-a-service) have it.)

[`docker/Caddyfile`](https://github.com/BytesRaw/modora/blob/main/docker/Caddyfile) does both, and
[Docker](docker.md#several-web-servers) shows the whole setup in one file.

### When a server disappears

| What stops | What happens |
|---|---|
| A web server that is stopped (`SIGTERM`) | With `stop_delay` it first leaves the proxy's rotation; it finishes the requests it has. Pages connect to another server by themselves. |
| A web server that dies | The requests it was working on fail, and none of them is half saved: each is one transaction. The proxy leaves it out within seconds. |
| A job server that is stopped | It finishes the jobs it is running for up to 30 seconds. |
| A job server that dies | PostgreSQL sees its connection close and other workers run its jobs again, from their start, within half a minute (up to a minute when the machine vanished without closing it). What such a job had written is rolled back. A job that calls another service may call it twice, see [Calling another service](guide/services.md#calling-another-service). |
| PostgreSQL | Nobody can work: requests are answered `503` until it is back, and then go on without a restart. For more than that, use a standby and an address that follows the primary. |
| The bucket | Files cannot be read or stored (`503`); everything else works. |

Keep one server more than the load needs, or the loss of one slows down everybody.

### Upgrades with several servers

Raise the `version` of a module whenever its models change: a server tells by it that the database
is newer than its own code, and stops serving it (`/web/ready` answers `503`) instead of writing
records the new version cannot use. With two web servers, `web1` and `web2`:

1. Back up, and see what will happen: `modora module upgrade --dry-run`.
2. Install the new code on `web2` and restart it. If the upgrade adds tables or columns it is not
   ready until step 3. Everybody works on `web1`.
3. On `web2`, run `modora module upgrade`. It is one transaction. While it runs, requests that need
   a table it changes wait, and are refused when that takes long, so do large upgrades when few
   people work.
4. `web2` is ready within seconds and `web1` is not any more.
5. Install the new code on `web1` and on the job servers and restart them.

New code that needs no upgrade (the dry run shows nothing to do) only needs the servers restarted
one after the other.

## Files in a bucket

The files of attachments can live in a bucket of an S3-compatible service instead of
`data_dir`, which is what several web servers need:

```ini
file_store = s3://acme-files/production
s3_endpoint = https://s3.example.com
s3_region = us-east-1
s3_access_key = …
```

with the secret in `MODORA_S3_SECRET_KEY`. The key needs to list the bucket and to read, write and
delete its objects; the bucket stays private. Each database has a folder of its own under the
prefix. `modora filestore create` creates a bucket that does not exist.

Files go through Modora, which checks who may read them. With `file_downloads = signed` it makes the
same checks and then sends the browser to an address of the bucket that works for a minute, which
takes large downloads off the web servers. Whoever has the address can use it for that minute.

To move a database that is in use:

```bash
modora filestore copy acme --to s3://acme-files/production     # while everybody works
# set file_store, restart the web servers and the job workers, then
modora filestore copy acme --from folder --to s3://acme-files/production   # what came meanwhile
modora filestore check acme                                     # every file against its hash
```

The copy can be stopped and started again, and works the other way with `--to folder`. Keep the
folder until the check has passed.

## Backups

A backup is one archive with a database and the files its attachments use, as they were at one
moment. Administrators choose when in **Settings → General settings → Backups**: every day or every
week, at what time, and how many to keep. The same from the command line:

```bash
modora backup schedule daily --at 2 --tz Europe/Paris --keep 14 -d acme
modora backup now -d acme
modora backup list -d acme
```

The job workers make the scheduled ones, for each database that has a schedule. The first one is made
at once. The oldest scheduled backups are removed when there are more than you keep; those made with
*Back up now* or `modora backup now` stay until you remove the files. Without job workers, let the
system run `modora backup now --scheduled` instead.

**Where they go** is set for the server, since whoever can choose it can send all data elsewhere:

```ini
backup_to = /mnt/backups          # a folder, better on another disk or machine
backup_to = s3://acme-backups     # or a bucket, with the s3_ options of the file store
```

Without it they are in `<data_dir>/backups`: enough against a mistake, not against a lost disk. Each
database has a folder of its own there. An archive holds everything, passwords' hashes and the secrets
in the settings included, so give nobody else access. For a bucket the archive is written to the
temporary folder first, which needs room for it.

**When one fails**, every administrator is told once a day, in the inbox and by email (with the module
`mail`), and it is tried again an hour later. **Settings → Backups** lists all of them with what went
wrong. When no job worker runs, nothing is made and nothing can warn you: look at *Last backup* in the
settings, or watch the folder.

**Check that they can be restored:**

```bash
modora backup verify -d acme
```

It restores the newest backup into a scratch database (`modora_scratch_…`, which nobody serves),
compares every row and every file with the archive, and removes the scratch database. On PostgreSQL the
role needs the right to create databases, and the server room for a second copy. The exit code is 1 when
something differs, so a weekly timer can run it.

**Restore** one into a new database, look at it, then point the host name at it:

```bash
modora backup restore acme_restored -d acme                              # the newest
modora backup restore acme_restored acme-20270115-010000.zip -d acme     # or another
modora host add acme.example.com acme_restored
```

A restored database is a complete copy: its scheduled actions run and its emails are sent as soon as
job workers serve it.

`modora db dump` and `modora db load` write and read the same archives at a path you name. They hold
the data as JSON lines, so they load into PostgreSQL or SQLite whatever they came from (the modules'
code must be installed): for moving between servers, and for test databases from production data.

For databases of many gigabytes, use PostgreSQL's own tools (`pg_dump -Fc`, or continuous archiving)
and back up `<data_dir>/filestore/<database>/` with them: the file store's files are named by
their content and never change, so incremental copies (`rsync`) work well. For files in a bucket,
turn on versioning or replicate it. Copy the files right after the database, not before it: files
that no record uses do no harm.

`modora db duplicate acme acme_staging` copies a database and its file store on the same
server, for a staging copy.

## Upgrades

To deploy new versions of Modora or of your modules:

1. Back up the database and the file store.
2. Install the new versions in the environment (`uv lock --upgrade-package …` then
   `uv sync`, or `pip install -U …`).
3. See what the upgrade would do: `modora module upgrade --dry-run` lists the migration
   scripts, the new tables and columns, and what would be deleted, with the number of rows and
   values. It only reads. A field or model that disappears from the code loses its data unless
   a [migration script](guide/modules.md#migrations) renames it.
4. Upgrade the database: `modora module upgrade` (every installed module), which runs the
   modules' migrations, updates the schema and reloads their data.
5. Restart the HTTP and job services.

Services started on a database that still waits for step 4 answer `503` and say so in the
log; they go on by themselves once it is upgraded.

The code of all databases served by one environment is one version, so upgrade every
database the environment serves. Run databases that must stay on different versions from
separate environments.

## Checklist

* [ ] PostgreSQL, with a dedicated role and a strong password, not reachable from outside.
* [ ] `http_host = 127.0.0.1` behind an HTTPS reverse proxy, `proxy_mode = true`.
* [ ] `list_db = false`, and a `dbfilter` matching only your databases or their
  [host names](#several-databases-and-host-names) listed.
* [ ] The `admin` password changed; users in the groups they need, no more.
* [ ] The proxy's access log without [private links](#reverse-proxy), or readable by few.
* [ ] At least one job worker running.
* [ ] A relay for calls between networks, checked in Settings ([Calls](#calls)).
* [ ] `data_dir` on persistent storage, or the bucket of `file_store`.
* [ ] A backup schedule for every database, `backup_to` on another machine, and `modora backup verify`
      run once.
* [ ] `workers` and PostgreSQL's `max_connections` sized together
      ([Production configuration](#production-configuration)).
* [ ] Never `--dev` in production: `reload` watches files and `debug` sends tracebacks to
      clients.
