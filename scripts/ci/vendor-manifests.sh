#!/bin/sh
# Keeps the upstream manifests vendored next to a kustomize unit (`<unit>/.../vendor/<file>`) identical to the
# upstream file named in that unit's kustomization.yaml. Vendoring exists so that Flux's `kustomize build` never
# fetches a manifest from the internet (an outage then fails the unit even though nothing changed in git).
#
# A vendored file is declared in a kustomization.yaml by a comment holding only the upstream URL, immediately
# followed by the resource entry for the local copy:
#
#   resources:
#     # https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.4.1/standard-install.yaml
#     - vendor/standard-install.yaml
#
# Renovate bumps the version inside that URL comment (customManagers in .github/renovate.json5 match it like they
# matched the former remote resource), then `check` fails until `update` has fetched the matching upstream file.
#
# `update` also records the URL and the sha256 of every vendored file in k8s/vendor.lock. The PR gate (`check`)
# works from that lock and downloads only what a PR changed, so an upstream that re-publishes an existing tag
# (the same URL with different bytes, seen for the Keycloak operator) or a download error cannot fail PRs that
# have nothing to do with that file. Upstream drift is what `drift` reports, from a scheduled workflow.
#
# Usage: scripts/ci/vendor-manifests.sh check|update|drift
#   check   offline for a file whose URL is unchanged: its sha256 must equal the locked one. A file whose URL
#           changed or has no lock entry is downloaded and must equal upstream, and the lock must match it
#   update  (re)download every vendored file from its comment's URL and rewrite k8s/vendor.lock
#   drift   download every vendored file and fail if one differs from its local copy (upstream re-published)
# Run from the repo root; `check` is invoked by the kustomize-build CI workflow, `drift` by vendor-drift.

set -eu

SCRIPTS_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "${SCRIPTS_DIR}/lib/common.sh"

LOCK=k8s/vendor.lock

usage() {
    echo "Usage: $0 check|update|drift" >&2
    exit 2
}

# Prints the sha256 (hex only) of the file given as $1.
sha256_of() {
    if command -v sha256sum > /dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    else
        shasum -a 256 "$1" | cut -d' ' -f1
    fi
}

# Prints "<sha256><TAB><url>" of the lock entry for the vendored file $1, nothing when there is none.
locked_entry() {
    [ -f "$LOCK" ] || return 0
    awk -F'\t' -v p="$1" '$3 == p { print $1 "\t" $2 }' "$LOCK"
}

# Prints "<url><TAB><path>" for every vendored file declared in the kustomization.yaml given as $1, with the path
# relative to the repo root. A declaration is a comment line holding only a URL, directly followed by a
# `- vendor/...` resource entry.
declared_vendored_files() {
    awk -v dir="$(dirname "$1")" '
        /^[[:space:]]*# https:\/\/[^[:space:]]+[[:space:]]*$/ { url = $2; next }
        /^[[:space:]]*- vendor\// && url != "" { print url "\t" dir "/" $2 }
        { url = "" }' "$1"
}

[ $# -eq 1 ] || usage
mode="$1"
case "$mode" in check | update | drift) ;; *) usage ;; esac

list=$(mktemp)
tmp=$(mktemp)
pairs=$(mktemp)
newlock=$(mktemp)
trap 'rm -f "$list" "$tmp" "$pairs" "$newlock"' EXIT
find k8s -name kustomization.yaml | sort > "$list"

status=0
count=0
tab=$(printf '\t')

# Downloads $1 into $tmp; logs and returns 1 on failure.
fetch() {
    if ! curl -fsSL --retry 3 --retry-delay 2 -o "$tmp" "$1"; then
        log error "download failed" "url" "$1" "file" "$2"
        return 1
    fi
}

# Listed into a file rather than piped, so the loops run in the current shell and `status`/`count` survive them.
while IFS= read -r kustomization; do
    declared_vendored_files "$kustomization" > "$pairs"
    while IFS="$tab" read -r url path; do
        [ -n "$url" ] || continue
        count=$((count + 1))

        case "$mode" in
        update)
            fetch "$url" "$path" || { status=1; continue; }
            mkdir -p "$(dirname "$path")"
            cp "$tmp" "$path"
            printf '%s\t%s\t%s\n' "$(sha256_of "$path")" "$url" "$path" >> "$newlock"
            log info "updated" "file" "$path"
            ;;
        drift)
            fetch "$url" "$path" || { status=1; continue; }
            if cmp -s "$tmp" "$path"; then
                log info "OK" "file" "$path"
            else
                log error "upstream differs from the vendored file (re-published?), run scripts/ci/vendor-manifests.sh update" "file" "$path" "url" "$url"
                status=1
            fi
            ;;
        check)
            entry=$(locked_entry "$path")
            locked_hash=${entry%%"$tab"*}
            locked_url=${entry#*"$tab"}
            if [ -n "$entry" ] && [ "$locked_url" = "$url" ]; then
                # URL unchanged since the last `update`: the file only has to be the one that was fetched then.
                if [ -f "$path" ] && [ "$(sha256_of "$path")" = "$locked_hash" ]; then
                    log info "OK" "file" "$path"
                else
                    log error "vendored file differs from $LOCK (hand-edited or missing), run scripts/ci/vendor-manifests.sh update" "file" "$path"
                    status=1
                fi
                continue
            fi
            # New file or changed URL (a Renovate bump): the file must be the upstream one, and the lock must say so.
            fetch "$url" "$path" || { status=1; continue; }
            if ! cmp -s "$tmp" "$path"; then
                log error "vendored file differs from upstream, run scripts/ci/vendor-manifests.sh update" "file" "$path" "url" "$url"
                status=1
            elif [ "$locked_url" != "$url" ] || [ "$locked_hash" != "$(sha256_of "$path")" ]; then
                log error "$LOCK is out of date for this file, run scripts/ci/vendor-manifests.sh update" "file" "$path" "url" "$url"
                status=1
            else
                log info "OK" "file" "$path"
            fi
            ;;
        esac
    done < "$pairs"
done < "$list"

if [ "$count" -eq 0 ]; then
    log error "no vendored files declared in any kustomization.yaml"
    status=1
fi

if [ "$mode" = update ] && [ "$status" -eq 0 ]; then
    sort -t "$tab" -k3 "$newlock" > "$LOCK"
    log info "wrote lock" "file" "$LOCK" "entries" "$count"
fi

# A lock entry whose file is no longer declared would never be checked again: fail instead of keeping it.
if [ "$mode" = check ] && [ -f "$LOCK" ] && [ "$(wc -l < "$LOCK" | tr -d ' ')" -ne "$count" ]; then
    log error "$LOCK has entries for files that are no longer declared, run scripts/ci/vendor-manifests.sh update" "entries" "$(wc -l < "$LOCK" | tr -d ' ')" "declared" "$count"
    status=1
fi

exit $status
