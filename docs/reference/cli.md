# Command line and configuration

Everything is done with the `modora` command. `modora --help` and `modora <command> --help`
list the options.

## Databases on the command line

`-d` / `--db` (and the database argument of `db` commands) is a URL or a name:

| Value | Database |
|---|---|
| `sqlite:///path/to/file.db` | A SQLite file. |
| `postgresql://user:password@host:5432/name` | A PostgreSQL database. |
| `name` | `name` next to the configured database: `<folder of db_url>/name.db` for SQLite, or the database `name` on the configured PostgreSQL server. |

Without `-d`, commands use the `db_url` option (default `sqlite:///modora.db`).

## Commands

### `modora run`

Run the HTTP server. It serves `-d` and the databases next to it (same folder or server) that
match `dbfilter`.

| Option | Meaning |
|---|---|
| `-d`, `--db` | Database URL or name. |
| `--addons-path` | Extra addons folder (repeatable). |
| `--workers N` | HTTP worker processes (default 0: one process). |
| `-p`, `--port`; `--host` | Where to listen (default `127.0.0.1:8069`). |
| `--server` | `granian` (default) or `uvicorn`. |
| `--dev reload`, `--dev debug` | Restart when Python files change; send tracebacks in error responses. Development only. |
| `-i`, `--install`; `-u`, `--upgrade` | Install or upgrade modules first (repeatable). Creates and initializes the database if needed, with `MODORA_ADMIN_PASSWORD` as the `admin` password (else a random one, printed). |
| `--with-demo` / `--without-demo` | Demo data for modules installed now. |
| `--job-workers N` | Job worker threads in the server process. |
| `--build` / `--no-build` | In a source checkout: build the web client first (default: when missing or out of date). |

### `modora db`

| Command | Effect |
|---|---|
| `modora db init [name] [-i module …] [--with-demo] [--admin-password PW] [--if-needed]` | Create the database if needed, install `base` (and the given modules), set the `admin` password (`MODORA_ADMIN_PASSWORD`, else a random one, printed). `--if-needed` leaves an initialized database as it is, for scripts that run at each start. |
| `modora db dump <archive.zip> [name]` | Write the database and its file store to a portable archive. |
| `modora db load <archive.zip> [name]` | Restore an archive into a new or empty database, SQLite or PostgreSQL, whatever it was dumped from. The modules' code must be available. |
| `modora db duplicate <target> [name]` | Copy a database and its file store; the copy gets a new `database.uuid`. |
| `modora db drop [name] [--yes]` | Drop the database and its file store (asks first unless `--yes`). |

### `modora backup`

Backups of a database with its files ([guide](../deployment.md#backups)). They go to `backup_to`.

| Command | Does |
|---|---|
| `now [--scheduled]` | Make a backup. It stays until somebody removes it; `--scheduled` counts it as one of the schedule, so the oldest of those go. |
| `schedule [daily\|weekly\|never] [--at HOUR] [--tz ZONE] [--keep N]` | Say when job workers make them, or show it. |
| `list` | The backups there are, the newest first. |
| `verify [name]` | Restore one (default: the newest) into a scratch database, compare every row and file, and drop it. Exit code 1 when something differs. |
| `restore <target> [name]` | Restore one into a new database. |

### `modora host`

Which database shows at which host name
([guide](../deployment.md#several-databases-and-host-names)). The list is kept in the database of
`db_url`; give `-d` when the server is started with another one.

| Command | Effect |
|---|---|
| `add HOST DATABASE` | Show a database at a name. The first name of a database is used in links; `--main` makes this one so. |
| `remove HOST` | Forget a name. |
| `list` | All names with their databases; `*` marks the ones used in links. |

### `modora filestore`

The files of attachments, in a folder or in a bucket (the option `file_store`).

| Command | Effect |
|---|---|
| `modora filestore copy [name] --to <store> [--from <store>] [--threads 8]` | Copy the files `<store>` does not have yet, comparing each with its hash. `<store>` is `folder` or `s3://<bucket>[/<prefix>]`; `--from` is the configured store by default. Stopped and started again, it goes on where it was. Exits with 1 when a file is damaged or missing. |
| `modora filestore check [name] [--in <store>]` | Read every file the attachments use and compare it with its hash. Exits with 1 when one is damaged or missing. |
| `modora filestore create` | Create the configured bucket if it does not exist. |

### `modora module`

| Command | Effect |
|---|---|
| `modora module install <modules…> [--with-demo]` | Install modules and the modules they depend on. |
| `modora module upgrade [modules…] [--dry-run]` | Upgrade modules (default: all installed): migrations, schema, data. `--dry-run` only shows what would run, be created and be deleted. |
| `modora module uninstall <modules…> [--yes]` | Uninstall modules and every module depending on them; their data is deleted. |
| `modora module off <modules…>`, `modora module on <modules…>` | Switch [connections](../guide/modules.md#connections) off and on; what they made stays. |
| `modora module list [--installed]` | Available and installed modules with their versions. |

### `modora shell`

Open Python with `env` (superuser), `registry`, `Command`, `fields`, `models`, `api` and
`sql` bound to a database. Uses IPython or ptpython when installed (`--interface`). Standard
input that is not a terminal runs as a script:

```bash
echo 'print(env["contact.contact"].search_count([]))' | modora shell -d demo
```

Nothing is committed unless the session calls `env.cr.commit()`.

### `modora jobs`

Run job and cron workers ([jobs](../guide/services.md#jobs)): with `-d` for that database, else for
the configured one, those with a host name and those that match a `dbfilter` you set
([several databases](../deployment.md#job-workers)).

| Option | Meaning |
|---|---|
| `--concurrency N` | Worker threads (default 1). |
| `-q`, `--queue` | Only these queues (repeatable). |
| `--once` | Run the due jobs and crons, then exit (for a system timer). |
| `--timeout S` | Seconds after which a started job counts as lost and is queued again (default 3600). |

### `modora service`

The web server and the job workers as [services of the system](../deployment.md#as-a-service).

| Command | Does |
|---|---|
| `install` | Install the services, or their new version, and start them. `--jobs N`, `--run-as ACCOUNT`, `--print` (show, change nothing), `--no-start`. Needs a configuration file (`-c`). |
| `uninstall` | Stop and remove them; configuration, data and account stay. |
| `start`, `stop`, `restart` | Control them. |
| `status` | Whether they run; exit status 3 when one does not. |
| `logs` | What they logged: `-n LINES` (100), `-f` to follow. |

All take `--name`, which tells several installations on one machine apart.

### `modora test`

Run the tests of installed modules ([testing](../guide/testing.md)): `--tags` selects them,
`-i` installs modules first, `--without-demo` creates a new database without demo data.

### `modora scaffold`

`modora scaffold <name> [folder] [--model library.book] [--title Library] [--license MIT]`
writes a new module into `folder` (default `addons`): a Python project with a model (fields,
a computed field, a constraint, actions, list, form and search views), its access rule,
menus, tests and a README. It installs and its tests pass as generated.

### `modora introspect`

Describe the database's models as JSON, for developers and coding agents
([writing an addon](../guide/addon-authors.md)): fields, methods and views, each with the
module it comes from.

| Option | Meaning |
|---|---|
| `-d`, `--db`; `--addons-path` | The database, and extra addons folders. |
| `-m`, `--model` | Only this model (repeatable). |
| `--addon` | Only the models this module defines or extends. |
| `--private` | Also the methods whose names start with `_`. |
| `--arch` | Also the combined architecture of each view type. |
| `-o`, `--output` | Write to this file instead of the standard output. |

### `modora i18n`

| Command | Effect |
|---|---|
| `modora i18n export <module> --lang fr [-o file]` | Write the module's terms (code, views, fields, data) to `i18n/fr.po`, keeping existing translations. |
| `modora i18n import <module> --lang fr_FR [-f file]` | Load the translations of the module's records into the database. |
| `modora i18n check [modules] --lang ar` | List the texts without a translation, of every installed module or the ones named. The exit code is 1 when there are any. |

### `modora config`

Print the effective configuration and where each value comes from:

```text
# config file: modora.conf
db_url           = sqlite:///modora.db    # default
http_port        = 9100    # env
workers          = 4    # file
```

### `modora web build`

In a source checkout, build the web client from `frontend/` (`--force` to rebuild). Installed
packages ship it built.

## Configuration

Options are read, highest precedence first, from the command line, `MODORA_<NAME>`
environment variables, the `[modora]` section of an INI file, and the defaults. The file is
`--config` / `-c`, else `MODORA_CONFIG`, else `./modora.conf` when it exists.

```ini
# modora.conf
[modora]
db_url = postgresql://modora:secret@localhost:5432/acme
data_dir = /var/lib/modora
http_host = 127.0.0.1
http_port = 8069
workers = 4
proxy_mode = true
list_db = false
dbfilter = ^acme$
```

| Option | Default | Meaning |
|---|---|---|
| `db_url` | `sqlite:///modora.db` | Database URL; names given to `-d` are resolved next to it. |
| `db_pool_size` | `10` | Connections each process keeps open to a database (PostgreSQL). |
| `db_pool_overflow` | `5` | Connections a process may add to them under load. |
| `db_pool_timeout` | `3` | Seconds a request waits for a connection when all of them are in use; then it is answered `503` with `Retry-After`. Jobs wait up to 30 seconds. |
| `db_idle` | `15` | Minutes after which a process that serves several databases unloads one nobody uses (0: never). |
| `addons_path` | | Extra folders containing modules, comma-separated. |
| `data_dir` | `.modora` | File store and other runtime data. |
| `file_store` | | Where the files of attachments are: `s3://<bucket>[/<prefix>]` for a bucket of an S3-compatible service, or empty for `<data_dir>/filestore`. |
| `backup_to` | | Where backups go: a folder, `s3://<bucket>[/<prefix>]`, or empty for `<data_dir>/backups`. |
| `file_downloads` | `server` | For files in a bucket. `server`: Modora passes them on. `signed`: after the same checks browsers are sent to an address of the bucket that works for a minute. |
| `s3_endpoint` | | Address of the service, `https://…` (empty: Amazon S3 in `s3_region`). |
| `s3_public_endpoint` | | Its address for browsers, when that is another one (`file_downloads = signed`). |
| `s3_region` | `us-east-1` | Region of the bucket. |
| `s3_access_key`, `s3_secret_key` | | The keys. Better set with `MODORA_S3_ACCESS_KEY` and `MODORA_S3_SECRET_KEY`; `modora config` does not show the secret. |
| `http_host` | `127.0.0.1` | Interface to bind. |
| `http_port` | `8069` | HTTP port. |
| `workers` | `0` | HTTP worker processes (0: one process). |
| `stop_delay` | `0` | Seconds `modora run` serves on after a stop signal while `/web/ready` answers `503`, so that a proxy in front of [several servers](../deployment.md#several-servers) sends requests elsewhere first. A second signal stops at once. |
| `job_workers` | `0` | Job worker threads started by `modora run`, for the same databases as `modora jobs`. |
| `dbfilter` | `.*` | Regular expression the database names served must match in full. `%h` is the requested host name, `%d` its first label (`^%d$` serves `acme.example.com` from the database `acme`). |
| `list_db` | `true` | Allow listing databases over HTTP. |
| `proxy_mode` | `false` | Trust the `X-Forwarded-For`, `-Host` and `-Proto` headers of a reverse proxy. |
| `max_request_size` | `134217728` | Largest request body accepted, in bytes (128 MiB). |
| `with_demo` | `false` | Load demo data when installing modules. |
| `log_level` | `info` | `debug`, `info`, `warning`, `error` or `critical`. |
| `log_slow_ms` | `2000` | Log HTTP requests slower than this many milliseconds (0: never). |
| `metrics_token` | | Serve [`/web/metrics`](http.md#metrics) to who sends this token (empty: not served). Better set with `MODORA_METRICS_TOKEN`; `modora config` does not show it. |
| `dev` | | Developer features, comma-separated: `reload`, `debug`. |

Lists (`addons_path`, `dev`) are comma-separated in files and environment variables;
booleans accept `true`/`false`, `yes`/`no`, `on`/`off`, `1`/`0`.

Other environment variables:

| Variable | Meaning |
|---|---|
| `MODORA_CONFIG` | The configuration file. |
| `MODORA_ADMIN_PASSWORD` | The admin password of a database created by `modora db init` or `modora run -i`. |
| `MODORA_TEST_PG_URL`, `MODORA_TEST_DB` | PostgreSQL for the pytest plugin ([testing](../guide/testing.md#with-pytest)). |
| `MODORA_TEST_S3_URL` | An S3-compatible service for its fixture `bucket_storage`, `http://<access key>:<secret key>@localhost:8333` (default: a small one inside the tests). |
