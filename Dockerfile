# syntax=docker/dockerfile:1
# SPDX-License-Identifier: Apache-2.0
#
# The Modora server image: the `modora` distribution with its built-in addons and the
# PostgreSQL driver, served by Granian. Built from this checkout:
#
#   docker build -t modora .
#   docker run --rm -p 8069:8069 modora run -i contact        # SQLite in the data volume
#
# Production use (PostgreSQL, job workers, configuration, own addons): docs/docker.md.

ARG PYTHON_VERSION=3.14
ARG NODE_VERSION=22
ARG UV_VERSION=0.13.10

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# ---------------------------------------------------------------- web client (any platform)
FROM --platform=$BUILDPLATFORM node:${NODE_VERSION}-slim AS web
WORKDIR /src
COPY frontend/ frontend/
# the pnpm version frontend/package.json names ("packageManager": "pnpm@x.y.z")
RUN npm install --global --no-fund --no-audit \
        "$(node -p 'require("./frontend/package.json").packageManager')"
RUN --mount=type=cache,id=modora-pnpm,target=/root/.cache/pnpm-store \
    cd frontend \
    && pnpm config set store-dir /root/.cache/pnpm-store \
    && pnpm install --frozen-lockfile \
    && pnpm build

# ---------------------------------------------------------------- wheel and pinned requirements
FROM --platform=$BUILDPLATFORM python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
# the workspace members' project files: uv reads them to export the lock file
COPY tests/addons/ tests/addons/
COPY packages/modora/ packages/modora/
COPY --from=web /src/packages/modora/src/modora/addons/web/static/dist/ \
     packages/modora/src/modora/addons/web/static/dist/
# the versions of uv.lock, as requirements with environment markers (any platform); the wheel
# carries the web client built above (no frontend/ here, so the build hook only checks it)
RUN --mount=type=cache,id=modora-uv,target=/root/.cache/uv \
    uv export --frozen --package modora --extra postgresql --no-default-groups \
        --no-emit-workspace --no-hashes --no-header --output-file /dist/requirements.txt \
    && uv build --package modora --wheel --out-dir /dist

# ---------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim AS runtime

ARG VERSION=dev
LABEL org.opencontainers.image.title="Modora" \
      org.opencontainers.image.description="Open-source Python framework for modular business applications" \
      org.opencontainers.image.source="https://github.com/BytesRaw/modora" \
      org.opencontainers.image.url="https://github.com/BytesRaw/modora" \
      org.opencontainers.image.vendor="Bytesraw" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}"

# a venv with pip, so derived images can `pip install` addon distributions
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=from=build,source=/dist,target=/dist \
    python -m venv /opt/modora \
    && uv pip install --python /opt/modora/bin/python --no-cache --compile-bytecode \
        --requirement /dist/requirements.txt \
    && uv pip install --python /opt/modora/bin/python --no-cache --compile-bytecode --no-deps \
        /dist/modora-*.whl

RUN groupadd --gid 1000 modora \
    && useradd --uid 1000 --gid modora --home-dir /var/lib/modora --no-create-home \
        --shell /usr/sbin/nologin modora \
    && mkdir -p /var/lib/modora /mnt/addons /etc/modora \
    && chown modora:modora /var/lib/modora
COPY docker/modora.conf /etc/modora/modora.conf

ENV PATH=/opt/modora/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MODORA_CONFIG=/etc/modora/modora.conf

USER modora
WORKDIR /var/lib/modora
VOLUME /var/lib/modora
EXPOSE 8069

# GET /web/health needs no database; job worker containers have no HTTP server and turn the
# check off (docker/compose.yaml)
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('MODORA_HTTP_PORT', '8069') + '/web/health', timeout=4)"]

ENTRYPOINT ["modora"]
CMD ["run"]
