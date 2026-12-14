#!/bin/sh
# Back up or restore File Mind: the database, the uploaded files, and Caddy's certificate
# authority, which every PC trusts. Runs in the backup service of compose.yaml.
#
#   Back up:  docker compose -f deploy/compose.yaml run --rm backup
#   Restore:  docker compose -f deploy/compose.yaml stop api caddy
#             docker compose -f deploy/compose.yaml run --rm backup restore filemind-20261213-170000
#             docker compose -f deploy/compose.yaml up -d
#
# Each backup is a folder in deploy/backups. It holds documents and password hashes: keep it
# as safe as the server itself.
set -eu
# Backups are for root only: they hold documents, password hashes and the private key of the
# certificate authority every PC trusts, which would let anyone pose as File Mind.
umask 077

case "${1:-backup}" in
backup)
    name="filemind-$(date -u +%Y%m%d-%H%M%S)"
    dir="/backups/$name.partial" # renamed when complete
    mkdir -p "$dir"
    # The database first. Files are only added, or deleted with their document, so the files
    # copied next hold every file the dump names, except a document's deleted meanwhile.
    pg_dump --format=custom --file="$dir/db.dump"
    # tar exits 1 when files change or go while it reads them, as uploads and deletes do on a
    # server in use. The archive is still whole. 2 is a real error, such as a full disk.
    # gzip -1: most files are PDFs, Word files and scans, which are compressed already.
    for part in files caddy; do
        tar -I 'gzip -1' -cf "$dir/$part.tar.gz" -C "/data/$part" . || [ $? -eq 1 ]
    done
    mv "$dir" "/backups/$name"
    echo "Backed up to deploy/backups/$name"
    ;;
restore)
    name="${2:?Name the backup to restore, such as filemind-20261213-170000}"
    dir="/backups/$name"
    [ -f "$dir/db.dump" ] || { echo "No backup at deploy/backups/$name" >&2; exit 1; }
    # Read both archives to the end first: a copy cut short must not cost the current files.
    gzip -t "$dir/files.tar.gz" "$dir/caddy.tar.gz" ||
        { echo "This backup is damaged; nothing was changed. Restore another one." >&2; exit 1; }
    others=$(psql -Atc "SELECT count(*) FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()")
    if [ "$others" != 0 ]; then
        echo "The server is still connected. Stop it first:" >&2
        echo "  docker compose -f deploy/compose.yaml stop api caddy" >&2
        exit 1
    fi
    pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error \
        --dbname="$PGDATABASE" "$dir/db.dump"
    for part in files caddy; do
        find "/data/$part" -mindepth 1 -delete
        tar -xzf "$dir/$part.tar.gz" -C "/data/$part"
    done
    echo "Restored $name. Start the server: docker compose -f deploy/compose.yaml up -d"
    ;;
*)
    echo "Usage: backup, or restore <name of a folder in deploy/backups>" >&2
    exit 2
    ;;
esac
