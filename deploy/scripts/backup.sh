#!/bin/sh
set -eu
umask 077

: "${ARTIFACT_ROOT:?}"
: "${BACKUP_ROOT:?}"
: "${BACKUP_RETENTION_DAYS:?}"

case "$BACKUP_ROOT" in
  /var/lib/eduagent/backups) ;;
  *) echo "unsafe BACKUP_ROOT" >&2; exit 2 ;;
esac

while true; do
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  target="$BACKUP_ROOT/$stamp"
  mkdir -p "$target"
  pg_dump --format=custom --file="$target/postgres.dump"
  if [ -d "$ARTIFACT_ROOT" ]; then
    find "$ARTIFACT_ROOT" -type f -exec sha256sum {} + | sort > "$target/artifact-manifest.sha256"
  else
    : > "$target/artifact-manifest.sha256"
  fi
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime "+$BACKUP_RETENTION_DAYS" -exec rm -rf -- {} +
  sleep 86400
done
