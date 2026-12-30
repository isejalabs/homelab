#!/bin/sh
# Copy the TrueNAS certificate and private key to the folder zot mounts, readable by the group of zot.
# Runs as root on the NAS, at boot and daily (see README.md). The originals are only read.
# The variables can be overridden to try the script elsewhere.
set -eu

name=${CERT_NAME:-fiona_prod}
src=${CERT_SRC:-/etc/certificates}
dst=${CERT_DST:-/mnt/natascha1/gamma/srv/zot/tls}
owner=${CERT_OWNER:-0}
group=${CERT_GROUP:-568}

# Stop before touching anything if a source file is missing or empty, so zot keeps the last good pair.
for ext in crt key; do
  if [ ! -s "$src/$name.$ext" ]; then
    echo "sync-cert: $src/$name.$ext is missing or empty" >&2
    exit 1
  fi
done

install -d -m 0750 -o "$owner" -g "$group" "$dst"

# Write both new files next to the old ones first, then rename them, so zot never reads a half-written file.
changed=
for ext in crt key; do
  if ! cmp -s "$src/$name.$ext" "$dst/tls.$ext"; then
    install -m 0440 -o "$owner" -g "$group" "$src/$name.$ext" "$dst/.tls.$ext.new"
    changed="$changed $ext"
  fi
done
for ext in $changed; do
  mv -f "$dst/.tls.$ext.new" "$dst/tls.$ext"
done

# Repair owner and mode of files that did not change.
chown "$owner:$group" "$dst/tls.crt" "$dst/tls.key"
chmod 0440 "$dst/tls.crt" "$dst/tls.key"
