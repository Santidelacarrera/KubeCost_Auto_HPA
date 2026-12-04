#!/bin/sh
# Copy the bundled Redis 7 multipart AOF from a stopped writer or a frozen snapshot.
set -eu
umask 077
export LC_ALL=C

fail() { echo "$*" >&2; exit 1; }
case "${1:-}" in
    backup) [ "$#" -eq 3 ] || fail "usage: backup SOURCE_DIR EMPTY_DEST_DIR" ;;
    restore) [ "$#" -eq 4 ] || fail "usage: restore BACKUP_DIR EMPTY_DEST_DIR EXPECTED_SHA256" ;;
    *) fail "choose backup or restore" ;;
esac
source_dir=$(cd "$2" && pwd -P)/appendonlydir
target=$(cd "$3" && pwd -P)
[ -d "$source_dir" ] && [ ! -L "$source_dir" ] || fail "missing AOF directory"
[ -s "$source_dir/appendonly.aof.manifest" ] || fail "missing or empty AOF manifest"

# The fixed staging name also serializes competing copies into this volume.
work="$target/.kca-redis-copy"
mkdir "$work" || fail "destination is busy or contains an interrupted copy"
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
for entry in "$target"/* "$target"/.[!.]* "$target"/..?*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    [ "$entry" = "$work" ] && continue
    if [ "$entry" = "$target/lost+found" ] && [ -d "$entry" ] && [ ! -L "$entry" ]; then
        continue
    fi
    fail "destination must be empty"
done
mkdir "$work/appendonlydir"
cd "$work/appendonlydir"
for entry in "$source_dir"/* "$source_dir"/.[!.]* "$source_dir"/..?*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    [ -f "$entry" ] && [ ! -L "$entry" ] || fail "unexpected AOF entry"
    name=${entry##*/}
    case "$name" in appendonly.aof.*) ;; *) fail "unexpected AOF filename" ;; esac
    case "$name" in *[!a-zA-Z0-9._-]*) fail "invalid AOF filename" ;; esac
    cp "$entry" "$name"
done
# Hash the copied bytes and names in deterministic order. Keep the expected
# digest separately so a damaged backup cannot supply its own replacement.
sha256sum appendonly.aof.* > "$work/hashes"
digest=$(sha256sum "$work/hashes")
digest=${digest%% *}
if [ "$1" = restore ] && [ "$digest" != "$4" ]; then
    fail "backup SHA-256 mismatch"
fi
# redis-check-aof also accepts legacy single-file AOFs. The bundled server
# expects a multipart manifest with an active incremental file at this path.
grep -Eq '^file appendonly\.aof\.[0-9]+\.incr\.aof seq [0-9]+ type i$' appendonly.aof.manifest \
    || fail "missing active incremental file in AOF manifest"
redis-check-aof appendonly.aof.manifest >&2
cd "$target"
sync -f "$target"
mv -T "$work/appendonlydir" "$target/appendonlydir"
sync -f "$target"
echo "$digest"
