#!/bin/sh
# Test: backups succeed while documents are uploaded, as on a server in use.
# Needs Docker. Runs its own compose project, filemind-backup-test, which publishes no
# ports and keeps its backups in its own volume; `down -v` removes all of it at the end.
# Run from the repository root: sh scripts/test-backup.sh
set -eu
export MSYS_NO_PATHCONV=1 # Git Bash on Windows: keep container paths as they are
export POSTGRES_PASSWORD=backup-test-only

c() {
    docker compose -p filemind-backup-test -f deploy/compose.yaml -f - "$@" <<'EOF'
services:
  db:
    ports: !reset []
  backup:
    volumes:
      - out:/backups
volumes:
  out:
EOF
}
churn=
# down leaves one-off containers, and the volumes they use: remove the uploads' first.
trap '[ -z "$churn" ] || docker container rm --force "$churn" >/dev/null
    c --profile tools down -v >/dev/null 2>&1' EXIT

# A file that every backup must hold.
c run --rm -T --no-deps --entrypoint sh backup -c 'mkdir -p /data/files/ab && echo kept > /data/files/ab/kept'
# Uploads, saved as the API saves them: a temp file in the same folder, then a rename.
churn=$(c run -d --no-deps --entrypoint sh backup -c '
    i=0
    while :; do
        i=$((i + 1))
        t=$(mktemp -p /data/files/ab)
        head -c 20000 /dev/urandom > "$t"
        mv "$t" "/data/files/ab/f$i"
    done')

failed=0
for n in 1 2 3; do
    if out=$(c run --rm -T backup 2>&1); then
        echo "backup $n: ok"
    else
        echo "backup $n: FAILED"
        echo "$out" | tail -3
        failed=1
    fi
done
[ "$failed" = 0 ] || exit 1

c run --rm -T --no-deps --entrypoint sh backup -c '
    n=0
    for d in /backups/filemind-*; do
        case "$d" in *.partial) echo "unfinished backup: $d"; exit 1 ;; esac
        tar -tzf "$d/files.tar.gz" | grep -qx ./ab/kept || { echo "$d lacks ./ab/kept"; exit 1; }
        n=$((n + 1))
    done
    [ "$n" = 3 ] || { echo "$n backups, not 3"; exit 1; }
    echo "3 complete backups, each with the file kept before the uploads"'
