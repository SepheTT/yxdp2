#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env.production}"
MODE="${1:---ensure-schema}"

log() { printf '[agent-runtime-db] %s\n' "$*" >&2; }
die() { printf '[agent-runtime-db][error] %s\n' "$*" >&2; exit 1; }

case "$MODE" in
  --ensure-schema|--role-only|--verify) ;;
  *) die "usage: $0 --ensure-schema|--role-only|--verify" ;;
esac

[[ -f "$ENV_FILE" ]] || die "missing env file: $ENV_FILE"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

SECRET_FILE="${AGENT_RUNTIME_PG_DSN_SECRET_FILE:-$ROOT_DIR/secrets/agent_runtime_pg_dsn}"
if [[ "$SECRET_FILE" != /* ]]; then
  SECRET_FILE="$ROOT_DIR/${SECRET_FILE#./}"
fi
export AGENT_RUNTIME_PG_DSN_SECRET_FILE="$SECRET_FILE"
[[ -f "$SECRET_FILE" && ! -L "$SECRET_FILE" ]] || die "Agent Runtime DSN secret must be a regular non-symlink file"

read -r secret_uid secret_gid secret_mode < <(python3 - "$SECRET_FILE" <<'PY'
import os, stat, sys
value = os.stat(sys.argv[1], follow_symlinks=False)
print(value.st_uid, value.st_gid, oct(stat.S_IMODE(value.st_mode))[2:])
PY
)
[[ "$secret_uid" == "0" && "$secret_gid" == "10001" && "$secret_mode" == "440" ]] \
  || die "Agent Runtime DSN secret must be root:10001 mode 0440"

read -r role_name role_password_b64 database_name < <(python3 - "$SECRET_FILE" <<'PY'
import base64
from pathlib import Path
from urllib.parse import unquote, urlsplit
import sys

value = urlsplit(Path(sys.argv[1]).read_text(encoding="utf-8").strip())
if value.scheme not in {"postgres", "postgresql"} or value.username != "agent_runtime_app":
    raise SystemExit("invalid Agent Runtime DSN identity")
if value.path != "/pharmacy_review" or not value.password or value.fragment:
    raise SystemExit("invalid Agent Runtime DSN database/password")
password = unquote(value.password)
if any(ord(char) < 32 or ord(char) == 127 for char in password):
    raise SystemExit("invalid Agent Runtime DSN password characters")
print(value.username, base64.b64encode(password.encode("utf-8")).decode("ascii"), value.path[1:])
PY
)
role_password="$(printf '%s' "$role_password_b64" | base64 -d)"
[[ "$role_name" == "agent_runtime_app" && "$database_name" == "pharmacy_review" ]] || die "secret identity mismatch"
[[ -n "${POSTGRES_PASSWORD:-}" ]] || die "POSTGRES_PASSWORD is required"

compose() {
  (cd "$ROOT_DIR" && docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@")
}

admin_psql() {
  compose exec -T \
    -e PGPASSWORD="$POSTGRES_PASSWORD" \
    postgres psql -h 127.0.0.1 -U postgres "$@"
}

role_sql=$(cat <<'SQL'
SELECT format(
  'CREATE ROLE agent_runtime_app LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L',
  convert_from(decode(:'role_password_b64','base64'),'UTF8')
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='agent_runtime_app') \gexec
SELECT format(
  'ALTER ROLE agent_runtime_app LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L',
  convert_from(decode(:'role_password_b64','base64'),'UTF8')
) \gexec
GRANT CONNECT ON DATABASE pharmacy_review TO agent_runtime_app;
SQL
)
if [[ "$MODE" != "--verify" ]]; then
  printf "\\set role_password_b64 '%s'\n%s\n" "$role_password_b64" "$role_sql" \
    | admin_psql -d postgres -v ON_ERROR_STOP=1 >/dev/null
fi

if [[ "$MODE" == "--role-only" ]]; then
  log "role-only bootstrap complete"
  exit 0
fi

if [[ "$MODE" == "--ensure-schema" ]]; then
  admin_psql -d pharmacy_review -v ON_ERROR_STOP=1 <<'SQL' >/dev/null
CREATE SCHEMA IF NOT EXISTS agent_runtime AUTHORIZATION agent_runtime_app;
ALTER SCHEMA agent_runtime OWNER TO agent_runtime_app;
GRANT USAGE, CREATE ON SCHEMA agent_runtime TO agent_runtime_app;
REVOKE ALL ON SCHEMA agent_runtime FROM PUBLIC;
SQL
fi

if [[ "$MODE" == "--verify" ]]; then
  admin_psql -d postgres -At -v ON_ERROR_STOP=1 -c \
    "SELECT rolcanlogin AND NOT rolsuper AND NOT rolinherit AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication FROM pg_roles WHERE rolname='agent_runtime_app'" \
    | grep -qx t || die "agent_runtime_app role policy is invalid"
  admin_psql -d pharmacy_review -At -v ON_ERROR_STOP=1 -c \
    "SELECT r.rolname FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner WHERE n.nspname='agent_runtime'" \
    | grep -qx agent_runtime_app || die "agent_runtime schema owner is invalid"
  admin_psql -d pharmacy_review -At -v ON_ERROR_STOP=1 -c \
    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND (has_table_privilege('agent_runtime_app',c.oid,'SELECT') OR has_table_privilege('agent_runtime_app',c.oid,'INSERT') OR has_table_privilege('agent_runtime_app',c.oid,'UPDATE') OR has_table_privilege('agent_runtime_app',c.oid,'DELETE'))" \
    | grep -qx 0 || die "agent_runtime_app has effective public business-table privileges"
fi

pgpass_password="${role_password//\\/\\\\}"
pgpass_password="${pgpass_password//:/\\:}"
role_verify_sql=$(cat <<'SQL'
BEGIN;
SELECT 1;
CREATE TABLE agent_runtime.__role_verify (id integer PRIMARY KEY);
INSERT INTO agent_runtime.__role_verify VALUES (1);
UPDATE agent_runtime.__role_verify SET id=2 WHERE id=1;
DELETE FROM agent_runtime.__role_verify WHERE id=2;
DROP TABLE agent_runtime.__role_verify;
DO $$
DECLARE forbidden_count bigint;
BEGIN
  SELECT count(*) INTO forbidden_count
  FROM pg_class relation
  JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
  WHERE namespace.nspname='public' AND relation.relkind IN ('r','p','v','m','f')
    AND (
      has_table_privilege('agent_runtime_app',relation.oid,'SELECT')
      OR has_table_privilege('agent_runtime_app',relation.oid,'INSERT')
      OR has_table_privilege('agent_runtime_app',relation.oid,'UPDATE')
      OR has_table_privilege('agent_runtime_app',relation.oid,'DELETE')
    );
  IF forbidden_count <> 0 THEN
    RAISE EXCEPTION 'agent_runtime_app has public business-table privileges';
  END IF;
END $$;
ROLLBACK;
SQL
)
{
  printf '127.0.0.1:5432:pharmacy_review:agent_runtime_app:%s\n' "$pgpass_password"
  printf '%s\n' "$role_verify_sql"
} | compose exec -T postgres sh -eu -c '
      pgpass_file="$(mktemp)"
      trap '\''rm -f "$pgpass_file"'\'' EXIT
      chmod 0600 "$pgpass_file"
      IFS= read -r pgpass_line
      printf "%s\n" "$pgpass_line" > "$pgpass_file"
      PGPASSFILE="$pgpass_file" psql -h 127.0.0.1 -U agent_runtime_app -d pharmacy_review -v ON_ERROR_STOP=1
    ' >/dev/null

policy_hash="$(printf '%s' 'LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION|CONNECT:pharmacy_review|OWNER:agent_runtime|PUBLIC_DML:none' | sha256sum | awk '{print $1}')"
log "verified role policy sha256:$policy_hash"
