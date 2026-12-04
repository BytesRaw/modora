#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Smoke test of the container image with docker/compose.yaml: PostgreSQL, the HTTP service and
# a job worker come up, the first start initializes the database, a user signs in over HTTP,
# a job queued from the shell is run by the job worker, and the services stop cleanly.
#
#   docker build -t modora:dev . && docker/smoke.sh modora:dev
set -euo pipefail

image=${1:-modora:dev}
here=$(cd "$(dirname "$0")" && pwd)
port=${MODORA_PORT:-18069}
export MODORA_IMAGE=$image MODORA_PORT=$port
export POSTGRES_PASSWORD=smoke-db-password MODORA_ADMIN_PASSWORD=smoke-admin-password
compose=(docker compose --file "$here/compose.yaml" --project-name modora-smoke)

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then "${compose[@]}" logs --no-color --tail 80 || true; fi
    "${compose[@]}" down --volumes --timeout 10 >/dev/null 2>&1 || true
    exit "$status"
}
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }

step "start PostgreSQL, the HTTP service and the job worker ($image)"
# --wait needs a health check on every service it starts, and the job worker has none
"${compose[@]}" up --detach --wait --wait-timeout 300 db web
"${compose[@]}" up --detach jobs

step "health check"
curl --fail --silent --show-error "http://127.0.0.1:$port/web/health"
echo

step "the database was initialized with the admin password of the environment"
jar=$(mktemp)
curl --fail --silent --show-error --cookie-jar "$jar" \
    --header "Content-Type: application/json" \
    --data "{\"login\": \"admin\", \"password\": \"$MODORA_ADMIN_PASSWORD\"}" \
    "http://127.0.0.1:$port/web/session/login" | grep --quiet '"contact"'
echo "signed in; the contact module is installed"

step "the web client is served"
curl --fail --silent --show-error "http://127.0.0.1:$port/web" | grep --quiet importmap
echo ok

step "a queued job is run by the job worker"
[ "$("${compose[@]}" ps --format '{{.State}}' jobs)" = running ]
"${compose[@]}" exec -T web modora shell <<'EOF'
contact = env["contact.contact"].create({"name": "queued"})
contact.with_delay().write({"name": "written by a job"})
env.cr.commit()
EOF
for _ in $(seq 1 30); do
    names=$("${compose[@]}" exec -T web modora shell <<'EOF'
print(env["contact.contact"].search([("name", "=", "written by a job")]).mapped("name"))
EOF
)
    if grep --quiet "written by a job" <<<"$names"; then break; fi
    sleep 1
done
grep --quiet "written by a job" <<<"$names"
echo ok

step "a restart finds the database initialized"
"${compose[@]}" restart web
"${compose[@]}" up --detach --wait --wait-timeout 120 web
initialized=$("${compose[@]}" logs --no-color web | grep --count "database modora initialized")
[ "$initialized" -eq 1 ]
curl --fail --silent --show-error "http://127.0.0.1:$port/web/health"
echo

step "the services stop on SIGTERM"
start=$(date +%s)
"${compose[@]}" stop --timeout 20 web jobs
elapsed=$(( $(date +%s) - start ))
echo "stopped in ${elapsed}s"
[ "$elapsed" -lt 15 ]

echo
echo "smoke test passed"
