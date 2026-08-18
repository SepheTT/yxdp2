#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture_dir="$(mktemp -d "$ROOT_DIR/.agent-runtime-role-test.XXXXXX")"
project_name="agent_runtime_role_test_${RANDOM}_$$"
report_dir="${AGENT_RUNTIME_VALIDATION_REPORT_DIR:-$ROOT_DIR/tasks/validation-artifacts/agent-runtime-phase6}"

cleanup() {
  docker run --rm \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v "$fixture_dir:/fixture" -w /fixture docker:27-cli \
    sh -c 'docker compose -f /fixture/docker-compose.prod.yml --env-file /fixture/.env.production down -v --remove-orphans' >/dev/null 2>&1 || true
  rm -rf "$fixture_dir"
}
trap cleanup EXIT

mkdir -p "$fixture_dir/scripts" "$fixture_dir/secrets"
cp "$ROOT_DIR/scripts/bootstrap-agent-runtime-db-role.sh" "$fixture_dir/scripts/"
cat > "$fixture_dir/docker-compose.prod.yml" <<'YAML'
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: test-admin-password
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 1s
      timeout: 2s
      retries: 30
YAML
cat > "$fixture_dir/.env.production" <<EOF
COMPOSE_PROJECT_NAME=$project_name
POSTGRES_PASSWORD=test-admin-password
AGENT_RUNTIME_PG_DSN_SECRET_FILE=../tmp/agent_runtime_pg_dsn
EOF
cat > "$fixture_dir/secrets/agent_runtime_pg_dsn" <<'EOF'
postgresql://agent_runtime_app:test-only-agent-runtime-pass-123456@postgres:5432/pharmacy_review
EOF

docker run --rm \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$fixture_dir:/fixture" -w /fixture docker:27-cli sh -eu -c '
    apk add --no-cache bash coreutils gzip postgresql-client python3 >/dev/null
    test -f /fixture/docker-compose.prod.yml
    compose() { docker compose -f /fixture/docker-compose.prod.yml --env-file /fixture/.env.production "$@"; }
    agent_runtime_psql() {
      {
        printf "%s\n" "127.0.0.1:5432:pharmacy_review:agent_runtime_app:test-only-agent-runtime-pass-123456"
        printf "%s\n" "$1"
      } | compose exec -T postgres sh -eu -c "
        pgpass_file=\$(mktemp)
        chmod 0600 \"\$pgpass_file\"
        IFS= read -r pgpass_line
        printf \"%s\\n\" \"\$pgpass_line\" > \"\$pgpass_file\"
        set +e
        PGPASSFILE=\"\$pgpass_file\" psql -h 127.0.0.1 -U agent_runtime_app -d pharmacy_review -At -v ON_ERROR_STOP=1
        status=\$?
        rm -f \"\$pgpass_file\"
        exit \"\$status\"
      "
    }
    cp secrets/agent_runtime_pg_dsn /tmp/agent_runtime_pg_dsn
    chown 0:10001 /tmp/agent_runtime_pg_dsn
    chmod 0440 /tmp/agent_runtime_pg_dsn
    compose up -d postgres
    until compose exec -T postgres pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done
    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE pharmacy_review" >/dev/null
    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      psql -U postgres -d pharmacy_review -v ON_ERROR_STOP=1 \
      -c "CREATE TABLE public.business_probe(id integer PRIMARY KEY); REVOKE ALL ON public.business_probe FROM PUBLIC" >/dev/null

    ENV_FILE=/fixture/.env.production scripts/bootstrap-agent-runtime-db-role.sh --ensure-schema
    ENV_FILE=/fixture/.env.production scripts/bootstrap-agent-runtime-db-role.sh --ensure-schema
    if agent_runtime_psql "SELECT * FROM public.business_probe" >/dev/null 2>&1; then
      printf "agent_runtime_app unexpectedly read public.business_probe\n" >&2
      exit 1
    fi
    agent_runtime_psql "CREATE TABLE agent_runtime.restore_probe(id integer PRIMARY KEY); INSERT INTO agent_runtime.restore_probe VALUES (1)" >/dev/null
    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      pg_dump -U postgres -d pharmacy_review | gzip > /fixture/postgres.sql.gz

    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
      -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '\''pharmacy_review'\'' AND pid <> pg_backend_pid()" >/dev/null
    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE pharmacy_review" >/dev/null
    compose exec -T -e PGPASSWORD=test-admin-password postgres \
      psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE pharmacy_review" >/dev/null
    ENV_FILE=/fixture/.env.production scripts/bootstrap-agent-runtime-db-role.sh --role-only
    gunzip -c /fixture/postgres.sql.gz | compose exec -T \
      -e PGPASSWORD=test-admin-password postgres psql -U postgres -d pharmacy_review -v ON_ERROR_STOP=1 >/dev/null
    ENV_FILE=/fixture/.env.production scripts/bootstrap-agent-runtime-db-role.sh --verify
    agent_runtime_psql "SELECT id FROM agent_runtime.restore_probe" | grep -qx 1
  '

mkdir -p "$report_dir"
python3 - "$report_dir/agent-runtime-phase6-db-role-bootstrap.json" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

payload = {
    "schema_version": "agent-runtime.phase6.db-role-bootstrap/v1",
    "status": "passed",
    "checks": [
        "ensure_schema_first_run",
        "ensure_schema_idempotent_replay",
        "effective_public_business_table_denied",
        "fresh_database_role_only_before_restore",
        "post_restore_role_and_schema_verification",
        "application_role_schema_dml",
    ],
    "completed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
}
Path(sys.argv[1]).write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
PY

printf '[agent-runtime-db-test] bootstrap/idempotency/fresh-restore passed\n'
