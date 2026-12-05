#!/bin/sh
# Fails when a container of a workload that Flux reconciles has no CPU request, no memory request or no memory limit
# (the workload baseline of #2350). Renders every environment's top-level Flux sync target with `flate build all`, so
# the pods that HelmRelease charts create are checked too, not only the plain manifests; values the chart sets by
# default count. Covers Deployments, StatefulSets, DaemonSets, Jobs and CronJobs, init containers included.
#
# Not covered, by design: Helm hook objects (`helm.sh/hook`, e.g. a chart's post-upgrade or pre-delete Job): Helm
# creates them outside the release, and a chart rarely exposes resources for them. Pods that an operator creates at
# runtime (CloudNativePG and Keycloak pods, Longhorn's CSI and instance-manager pods, kopiur's mover Jobs) are not
# in the rendered output either; for CloudNativePG and Keycloak the custom resource carries the values.
#
# Usage: scripts/ci/check-workload-resources.sh
# Takes no arguments; run from the repo root (invoked by the flate-test CI workflow). Needs flate, yq and gum.

set -eu

SCRIPTS_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "${SCRIPTS_DIR}/lib/common.sh"

# home-operations/flate/action sets FLATE_BASE (default: the repo's default branch) to enable its changed-only
# mode. This check renders the full tree per env, not just a PR's diff, so unset it (as flate-test-all.sh does).
unset FLATE_BASE

# Prints "<namespace> <kind>/<name> <container> <missing,fields>" for every container of a rendered workload (read
# from stdin as a multi-document YAML stream) that lacks requests.cpu, requests.memory or limits.memory. Prints
# nothing when every container has all three. The sed drops the empty line yq prints for each non-matching document.
missing_resources() {
    yq -N '
        select(.kind == "Deployment" or .kind == "StatefulSet" or .kind == "DaemonSet" or .kind == "Job" or .kind == "CronJob") |
        select((.metadata.annotations["helm.sh/hook"] // "") == "") |
        . as $w |
        ($w.spec.jobTemplate.spec.template.spec // $w.spec.template.spec) as $p |
        (($p.initContainers // []) + ($p.containers // []))[] |
        . as $c |
        ([
            (if $c.resources.requests.cpu == null then "requests.cpu" else "" end),
            (if $c.resources.requests.memory == null then "requests.memory" else "" end),
            (if $c.resources.limits.memory == null then "limits.memory" else "" end)
        ] | map(select(. != "")) | join(",")) as $missing |
        select($missing != "") |
        [$w.metadata.namespace, $w.kind + "/" + $w.metadata.name, $c.name, $missing] | join(" ")
    ' | sed '/^$/d'
}

rendered=$(mktemp)
errors=$(mktemp)
trap 'rm -f "$rendered" "$errors"' EXIT

status=0

# Checks each env in turn, tracking the worst exit status across all of them rather than bailing on the first
# failure, so one env's gap doesn't hide another's.
for env in $(list_environments); do
    dir="k8s/bootstrap/cluster/flux/envs/$env"

    if ! flate build all --no-progress --path "$dir" > "$rendered" 2> "$errors"; then
        log_debug_output "$(cat "$errors")"
        log error "flate build failed" "unit" "$dir"
        status=1
        continue
    fi

    gaps=$(missing_resources < "$rendered")
    if [ -n "$gaps" ]; then
        echo "$gaps" | while read -r namespace workload container missing; do
            log error "container without resources baseline" "env" "$env" "namespace" "$namespace" \
                "workload" "$workload" "container" "$container" "missing" "$missing"
        done
        status=1
        continue
    fi

    log info "OK" "unit" "$dir"
done

exit $status
