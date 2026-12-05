#!/bin/bash
# Finds kopiur staging PVCs that were provisioned with `dataLocality: strict-local` (the old behaviour of the
# longhorn-scratch-ext4/-xfs classes, see #2529) and, with --apply, clears the ones that are stuck by deleting
# their owning Snapshot. kopiur's Snapshot finalizer then removes the staging PVC and VolumeSnapshot, and
# the next scheduled run (or `just backup::kopiur::create`) starts fresh on a `best-effort` volume.
#
# A StorageClass change does not reach PVs that already exist, so this is the way to get rid of them: a
# stuck run holds on to its strict-local volume (mover pod in ContainerCreating with an attach error, or
# unschedulable because the PV's node affinity points at the node that holds the replica). Run it once after
# the classes were recreated; it should list nothing afterwards, because new staging volumes are best-effort.
#
# Default is a dry run that only lists. With --apply it deletes the Snapshot of every row marked `stuck`, and
# nothing else. Rows are classified like this:
#   running   mover pod is Running or Succeeded: left alone, a working run is not interrupted
#   wait      not running yet but younger than --min-age: may still start, check again later
#   stuck     mover pod not running and older than --min-age, Snapshot not finished: deleted with --apply
#   finished  Snapshot already Succeeded/Failed but the staging PVC is still there: never touched (deleting a
#             Snapshot also removes its backup record); delete the PVC by hand if it stays
#   orphan    no Snapshot with the PVC's name (minus -src): reported only, delete the PVC by hand
#
# Usage: scripts/ops/kopiur/reset-staging.sh [-e <env>] (-n <ns> | -A) [--apply] [--min-age <seconds>]
# -n/--namespace and -A/--all-namespaces are mutually exclusive; exactly one is required.
# -e/--environment selects the kubecontext; omit it to use whatever context is already current.
# --min-age is how old a staging PVC must be (seconds, default 600) before it counts as stuck.
set -euo pipefail

SCRIPTS_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
. "${SCRIPTS_DIR}/lib/common.sh"

usage() {
    echo "Usage: $(basename "$0") [-e <env>] (-n <ns> | -A) [--apply] [--min-age <seconds>]" >&2
    exit 1
}

ENV=""
NS=""
ALL_NS=0
APPLY=0
MIN_AGE=600
while [ $# -gt 0 ]; do
    case "$1" in
        -e | --environment)
            ENV="$2"
            shift 2
            ;;
        -n | --namespace)
            NS="$2"
            shift 2
            ;;
        -A | --all-namespaces)
            ALL_NS=1
            shift
            ;;
        --apply)
            APPLY=1
            shift
            ;;
        --min-age)
            MIN_AGE="$2"
            shift 2
            ;;
        -h | --help) usage ;;
        -*) unknown_flag "$1" ;;
        *) usage ;;
    esac
done

[ -n "${ENV}" ] && validate_environment "${ENV}"

CTX_ARGS=()
if [ -n "${ENV}" ]; then
    CTX_ARGS=(--context "$(kubecontext_for_environment "${ENV}")")
fi

# Recorded for log()'s automatic "context" field (see lib/common.sh) so every log line below shows which
# context this is operating against, even when -e/--environment was omitted (#1305).
LOG_CTX="${ENV:+$(kubecontext_for_environment "${ENV}")}"
: "${LOG_CTX:=$(kubectl config current-context 2>/dev/null || echo unknown)}"

if [ "${ALL_NS}" -eq 1 ] && [ -n "${NS}" ]; then
    log fatal "-n/--namespace and -A/--all-namespaces are mutually exclusive"
    exit 1
fi
if [ "${ALL_NS}" -eq 0 ] && [ -z "${NS}" ]; then
    log fatal "one of -n/--namespace or -A/--all-namespaces is required"
    exit 1
fi
case "${MIN_AGE}" in
    '' | *[!0-9]*)
        log fatal "--min-age must be a whole number of seconds" "value" "${MIN_AGE}"
        exit 1
        ;;
esac

NS_ARGS=(-n "${NS}")
[ "${ALL_NS}" -eq 1 ] && NS_ARGS=(-A)

# Runs kubectl against the selected context. The ${arr[@]+...} form is needed because CTX_ARGS is empty without
# -e/--environment, and bash 3.2 (macOS /bin/bash) treats an empty array as unbound under `set -u`.
kc() {
    kubectl ${CTX_ARGS[@]+"${CTX_ARGS[@]}"} "$@"
}

TMP=$(mktemp -d)
trap 'rm -rf "${TMP}"' EXIT

kc get pvc "${NS_ARGS[@]}" -o json >"${TMP}/pvc.json"
kc get pv -o json >"${TMP}/pv.json"
kc get pod "${NS_ARGS[@]}" -o json >"${TMP}/pod.json"
kc get snapshot.kopiur.home-operations.com "${NS_ARGS[@]}" -o json >"${TMP}/snapshot.json"

# One tab-separated row per staging PVC whose volume is strict-local:
# namespace, pvc, snapshot, snapshot phase, mover pod state, age in seconds, classification (see header).
# A PV that records no dataLocality but carries a node affinity (only strict-local volumes do) counts as
# strict-local too. PVCs that are not bound yet are skipped: they will be provisioned by the current class.
ROWS=$(jq -r --argjson minage "${MIN_AGE}" \
    --slurpfile pvs "${TMP}/pv.json" --slurpfile pods "${TMP}/pod.json" --slurpfile snaps "${TMP}/snapshot.json" '
    ($pvs[0].items | map({key: .metadata.name, value: (.spec.csi.volumeAttributes.dataLocality
        // (if .spec.nodeAffinity then "strict-local" else "unknown" end))}) | from_entries) as $loc
    | ($snaps[0].items | map({key: (.metadata.namespace + "/" + .metadata.name), value: (.status.phase // "Unknown")}) | from_entries) as $sn
    | .items[]
    | select(.spec.dataSource.kind == "VolumeSnapshot"
        and ((.spec.storageClassName // "") | startswith("longhorn-scratch"))
        and ((.spec.volumeName // "") != ""))
    | . as $c
    | select(($loc[$c.spec.volumeName] // "unknown") == "strict-local")
    | ($c.metadata.name | sub("-src$"; "")) as $snap
    | ($sn[$c.metadata.namespace + "/" + $snap]) as $sphase
    | ([$pods[0].items[] | select(.metadata.namespace == $c.metadata.namespace
        and ([.spec.volumes[]?.persistentVolumeClaim.claimName] | index($c.metadata.name)))] | first) as $pod
    | (if $pod == null then "none"
       else $pod.metadata.name + ":" + $pod.status.phase + (
         ([$pod.status.containerStatuses[]?.state.waiting.reason,
           ($pod.status.conditions[]? | select(.type == "PodScheduled" and .status == "False") | .reason)]
          | map(select(. != null)) | first // "") | if . == "" then "" else "/" + . end)
       end) as $podstate
    | ((now - ($c.metadata.creationTimestamp | fromdateiso8601)) | floor) as $age
    | (if $sphase == null then "orphan"
       elif ($sphase == "Succeeded" or $sphase == "Failed") then "finished"
       elif ($pod != null and ($pod.status.phase == "Running" or $pod.status.phase == "Succeeded")) then "running"
       elif $age < $minage then "wait"
       else "stuck" end) as $action
    | [$c.metadata.namespace, $c.metadata.name, $snap, ($sphase // "-"), $podstate, ($age | tostring), $action]
    | @tsv' "${TMP}/pvc.json")

if [ -z "${ROWS}" ]; then
    log info "no strict-local staging PVC found, nothing to reset"
    exit 0
fi

{
    printf 'NAMESPACE\tSTAGING-PVC\tSNAPSHOT\tPHASE\tMOVER-POD\tAGE-S\tACTION\n'
    printf '%s\n' "${ROWS}"
} | column -t -s "$(printf '\t')"

STUCK=$(printf '%s\n' "${ROWS}" | awk -F'\t' '$7 == "stuck"')
if [ -z "${STUCK}" ]; then
    log info "no stuck run to clear" "hint" "rows marked wait may still start, run again after --min-age"
    exit 0
fi
if [ "${APPLY}" -eq 0 ]; then
    log info "dry run, nothing deleted; --apply deletes the Snapshot of every row marked stuck"
    exit 0
fi

# Deletes one stuck Snapshot and waits for kopiur's finalizer to remove its staging PVC. Returns non-zero
# when the PVC is still there after five minutes, so the caller can report it without stopping the others.
reset_one() {
    local ns="$1" pvc="$2" snap="$3"

    log info "deleting stuck Snapshot" "namespace" "${ns}" "snapshot" "${snap}"
    kc delete snapshot.kopiur.home-operations.com "${snap}" -n "${ns}" --wait=false >/dev/null
    if ! kc wait --for=delete "pvc/${pvc}" -n "${ns}" --timeout=300s >/dev/null 2>&1; then
        log error "staging PVC still present after 5 minutes" "namespace" "${ns}" "pvc" "${pvc}"
        return 1
    fi
    log info "staging PVC removed" "namespace" "${ns}" "pvc" "${pvc}"
}

FAILED=0
while IFS=$'\t' read -r ns pvc snap _ _ _ _; do
    reset_one "${ns}" "${pvc}" "${snap}" || FAILED=1
done <<<"${STUCK}"

if [ "${FAILED}" -ne 0 ]; then
    log fatal "at least one staging PVC was not removed, see above"
    exit 1
fi
log info "done: start fresh runs with 'just backup::kopiur::create <app> -n <ns>' or wait for the schedule"
