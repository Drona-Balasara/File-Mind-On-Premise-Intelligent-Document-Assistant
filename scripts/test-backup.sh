#!/bin/sh
# Test: backups succeed while documents are uploaded, as on a server in use, and restore
# brings back their database and files, but refuses a damaged copy without changing anything.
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

# A row and a file that every backup must hold.
c run --rm -T --entrypoint psql backup -qc 'CREATE TABLE kept (x int); INSERT INTO kept VALUES (7)'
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
        [ "$(stat -c %a "$d" "$d"/*)" = "$(printf "700\n600\n600\n600")" ] ||
            { echo "$d can be read by others"; exit 1; }
        n=$((n + 1))
    done
    [ "$n" = 3 ] || { echo "$n backups, not 3"; exit 1; }
    echo "3 complete backups, each with the file kept before the uploads"'

# Restore, with the uploads stopped as the API is for a real one. Change the data first.
docker container rm --force "$churn" >/dev/null
churn=
c run --rm -T --entrypoint psql backup -qc 'DROP TABLE kept'
first=$(c run --rm -T --no-deps --entrypoint sh backup -c '
    cd /backups && first=$(ls | head -1) && cp -r "$first" damaged && echo "$first"
    head -c 1000 "$first/files.tar.gz" > damaged/files.tar.gz # a copy cut short
    echo new > /data/files/new')
if c run --rm -T backup restore damaged >/dev/null 2>&1; then echo "restored a damaged backup"; exit 1; fi
c run --rm -T --no-deps --entrypoint sh backup -c '[ -f /data/files/new ] && [ -f /data/files/ab/kept ]' ||
    { echo "the damaged backup changed the files"; exit 1; }
echo "a damaged backup: refused, nothing changed"
c run --rm -T backup restore "$first" >/dev/null
c run --rm -T --entrypoint sh backup -c '
    [ "$(psql -Atc "SELECT x FROM kept")" = 7 ] || { echo "the table did not come back"; exit 1; }
    [ -f /data/files/ab/kept ] && [ ! -e /data/files/new ] || { echo "files not as backed up"; exit 1; }
    echo "restore: the table and files are back as backed up"'
