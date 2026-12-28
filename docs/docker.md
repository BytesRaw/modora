# Docker

The Modora image runs the server, the job workers and every `modora` command. With
PostgreSQL in a second container, it is a complete installation.

## The image

```text
ghcr.io/bytesraw/modora:0.3.0     a release
ghcr.io/bytesraw/modora:0.3       the latest release of a minor series
ghcr.io/bytesraw/modora:latest    the latest release
```

Images are published for `linux/amd64` and `linux/arm64`. To build one from a checkout of the
repository (the web client is built inside, no Node.js needed on the host):

```bash
docker build -t modora .
```

| | |
|---|---|
| Contents | Python 3.14, `modora` with its built-in addons and the PostgreSQL C driver, in the virtual environment `/opt/modora` (on `PATH`). |
| Entry point | `modora`: the arguments are a command (`run`, `jobs`, `shell`, `db …`, `module …`). Without one, `modora run`. |
| User | `modora` (uid and gid 1000), not root. |
| `/var/lib/modora` | The volume for the `data_dir`: the file store (`filestore/<database>/`) and SQLite databases. It must persist. |
| `/mnt/addons` | The `addons_path`: mount folders of addons here. |
| `/etc/modora/modora.conf` | The default configuration (`MODORA_CONFIG`). |
| Port | 8069. |
| Health check | `GET /web/health` on `MODORA_HTTP_PORT` (default 8069), every 30 seconds. |

The default configuration listens on all interfaces of the container and keeps a SQLite
database in the volume, enough to try the image:

```bash
docker run --rm -p 127.0.0.1:8069:8069 -e MODORA_ADMIN_PASSWORD=admin \
  ghcr.io/bytesraw/modora run -i contact
```

`run -i contact` creates and initializes the database when it does not exist, installs
`contact` when it is missing, then serves. Open <http://localhost:8069> and sign in as `admin`.
Without `MODORA_ADMIN_PASSWORD` the first start prints a random password to the log.

## With PostgreSQL: Docker Compose

`docker/compose.yaml` in the repository runs three services from the image and PostgreSQL:

* `web`: `modora run` with two HTTP workers, published on `127.0.0.1:8069` for a reverse
  proxy on the host;
* `jobs`: `modora jobs`, the job and scheduled action worker (emails, reports, anything
  queued with `with_delay()`);
* `db`: PostgreSQL 18, its data in a volume.

```{literalinclude} ../docker/compose.yaml
:language: yaml
```

Copy it to a folder of the server, next to a `.env` file that only its owner can read:

```bash
POSTGRES_PASSWORD=a-long-random-password
MODORA_ADMIN_PASSWORD=the-first-admin-password
```

```bash
docker compose up -d
docker compose logs -f web
```

The first start of `web` creates the database `modora` and installs `contact` (edit the
`run -i …` command for your modules); `jobs` waits until `web` answers. Later starts find the
modules installed and serve at once.

Since the password goes into the database URL, keep it to letters, digits, `-` and `_`, or
percent-encode the other characters.

## Several web servers

`docker/compose.cluster.yaml` runs two web servers behind a proxy ([Caddy](https://caddyserver.com)),
a job server, PostgreSQL and an S3-compatible service for the files. Copy it and
`docker/Caddyfile` to a folder with this `.env`:

```bash
POSTGRES_PASSWORD=a-long-random-password
MODORA_ADMIN_PASSWORD=the-first-admin-password
MODORA_S3_SECRET_KEY=another-long-random-password
MODORA_SITE=acme.example.com        # the proxy gets a certificate for it; without it, HTTP
```

```bash
docker compose -f compose.cluster.yaml up -d
```

```{literalinclude} ../docker/compose.cluster.yaml
:language: yaml
:start-at: "name: modora-cluster"
```

On one machine the two web servers let you restart or upgrade one while people work on the other.
To survive the loss of a machine, put each service on its own (or in your orchestrator) with the
same settings, and use a PostgreSQL with a standby and a bucket that keeps copies.
[Several servers](deployment.md#several-servers) says what every server needs and what happens when
one disappears.

To upgrade while people work:

```bash
alias dc="docker compose -f compose.cluster.yaml"
dc pull web1 web2 jobs
dc up -d --no-deps web2                              # the new code, not used until it is ready
dc run --rm --no-deps web2 module upgrade
dc up -d --no-deps web1 jobs
```

`docker/cluster_smoke.py` tests this file: it signs in on one server and works on the other, stops
and kills servers while records are saved and jobs run, and checks that nothing is lost.

## Configuration

Every [option](reference/cli.md#configuration) can be set with a `MODORA_<NAME>` environment
variable, which wins over the configuration file. The image's file sets:

```{literalinclude} ../docker/modora.conf
:language: ini
```

To keep the settings, secrets included, out of the Compose file, mount a file of your own and
point `MODORA_CONFIG` at it, for instance as a Compose secret:

```yaml
services:
  web:
    environment:
      MODORA_CONFIG: /run/secrets/modora.conf
    secrets: [modora.conf]

secrets:
  modora.conf:
    file: ./modora.conf      # [modora] db_url = postgresql://…, workers = 4 …
```

A value from the environment still wins over the file, so remove the variables the file
replaces. `MODORA_ADMIN_PASSWORD` is only read when a database is created.

The sizing advice of [Production configuration](deployment.md#production-configuration)
applies: `MODORA_WORKERS` HTTP processes per `web` container, `--concurrency` threads per
`jobs` container, and enough PostgreSQL connections for all of them.

## Commands

Run commands in the `web` container while it serves, or in a container of their own:

```bash
docker compose exec web modora shell                         # a Python shell with env
docker compose exec web modora db dump /var/lib/modora/backup-2027-01-15.zip
docker compose run --rm web module install library           # a one-off container
docker compose run --rm web module list --installed
```

`exec` runs `modora` in the running container (the entry point is not used, so name the
command); `run --rm web …` starts a new container from the `web` service with the given
`modora` arguments.

## Your own modules

Modules packaged as distributions go into an image of your own built on Modora's:

```dockerfile
FROM ghcr.io/bytesraw/modora:0.3
USER root
RUN pip install --no-cache-dir "modora-acme-library==1.4.2"
# or from the source folders next to this Dockerfile:
# COPY acme_library /src/acme_library
# RUN pip install --no-cache-dir /src/acme_library && rm -rf /src
USER modora
```

Build it, then use its name as the Compose file's image
(`MODORA_IMAGE=registry.example.com/acme:2027.1`). An image pins the code of every module, so
each deployment is one tag and rolls back by tag.

Modules in plain folders (a manifest, no `pyproject.toml` needed) can instead be mounted into
`/mnt/addons`, the image's addons path:

```yaml
    volumes:
      - modora-data:/var/lib/modora
      - ./addons:/mnt/addons:ro
```

Mount them into `web` and `jobs` alike: both load the modules.

## Upgrades

1. Back up (below).
2. Pull or build the new image: `docker compose pull`.
3. Stop the Modora services and upgrade the database with the new code:

   ```bash
   docker compose stop web jobs
   docker compose run --rm web module upgrade
   ```

4. Start them again: `docker compose up -d`.

## Backups

Choose a schedule in **Settings → General settings → Backups**: the `jobs` container makes them. They
are in the volume of the data folder, unless `MODORA_BACKUP_TO` names a bucket, which outlives this
machine. An archive of the database and its files by hand:

```bash
docker compose exec web modora db dump /var/lib/modora/backups/acme-$(date +%F).zip
docker compose cp web:/var/lib/modora/backups/acme-$(date +%F).zip .
```

For large databases, use PostgreSQL's format and copy the file store from the volume:

```bash
docker compose exec -T db pg_dump -U modora -Fc modora > modora-$(date +%F).dump
docker compose cp web:/var/lib/modora/filestore ./filestore-$(date +%F)
```

The [backup advice](deployment.md#backups) of the deployment guide applies.

## Behind a reverse proxy

The Compose file publishes the server on the host's loopback interface only, with
`MODORA_PROXY_MODE=true`: put the [nginx configuration](deployment.md#reverse-proxy) of the
deployment guide (or any proxy that terminates TLS, sets `X-Forwarded-For`,
`X-Forwarded-Host` and `X-Forwarded-Proto`, and upgrades `/websocket`) in front of it. To reach
it without a proxy, set `MODORA_PROXY_MODE` to `"false"`: otherwise any client could claim
another address with these headers.
