#!/usr/bin/env python3
"""Record the counters and graphs at the start or end of a measurement window of the Prometheus proof of concept.

Run from a workstation with SSH as root to the Proxmox hosts, a kubeconfig and a Talos config for the cluster. It only
reads. Into OUT_DIR it writes `edge-<label>-<time>.json.gz` with:
  hosts       per Proxmox host: boot id, uptime, ZFS written bytes per dataset (kstat objset), written sectors per zvol
              and per physical disk (/proc/diskstats), NVMe data units written (SMART), and the Proxmox RRD (timeframes
              day and week) of the host and of the guests of the measurement
  apiserver   process CPU, memory, start time and request total from the apiserver's own /metrics
  talos       CPU time and resident memory of the etcd and kube-apiserver processes of the control plane
  kubelet     per node: cumulative CPU and working set of every container (stats/summary)
  errors      every source that could not be read; the run does not stop for one

The RRD keeps fine resolution only briefly (PVE averages it away), so take an edge at least at every window start and
end; the report uses the finest series that covers the window.

Usage: poc-window-edge.py --label start|end|... --out DIR [--context admin@qa-homelab] [--talos-context qa-homelab]
       [--control-plane IP] [--talosctl "mise x talosctl@1.14.7 -- talosctl"]
"""

import argparse
import datetime
import gzip
import json
import os
import shlex
import subprocess
import sys

HOSTS = ("pve1", "pve4", "pve5", "pve6")
HOST_DOMAIN = "home.iseja.net"
# guests of the measurement: every VM or container whose name starts with one of these
GUEST_PREFIXES = ("qa-", "monitoring1")

# Runs on a Proxmox host, fed to `python3 -` over SSH; prints one JSON object.
REMOTE = r'''
import glob, json, os, re, subprocess, sys, time

prefixes = tuple(sys.argv[1].split(","))
node = os.uname().nodename.split(".")[0]
out = {"node": node, "time": time.time(), "errors": []}


def read(path):
    """Return the content of a file."""
    with open(path) as handle:
        return handle.read()


def run(*args):
    """Return the parsed JSON output of a command."""
    return json.loads(subprocess.run(args, capture_output=True, text=True, check=True, timeout=60).stdout)


out["boot_id"] = read("/proc/sys/kernel/random/boot_id").strip()
out["uptime_s"] = float(read("/proc/uptime").split()[0])

zfs = {}
for path in glob.glob("/proc/spl/kstat/zfs/*/objset-*"):
    lines = read(path).splitlines()
    values = {line.split()[0]: line.split(None, 2)[2] for line in lines[2:]}
    zfs[values["dataset_name"]] = {"crtime": int(lines[0].split()[5]), "nwritten": int(values["nwritten"]),
                                   "nread": int(values["nread"])}
out["zfs"] = zfs

sectors = {line.split()[2]: int(line.split()[9]) for line in read("/proc/diskstats").splitlines()}
out["disk_sectors_written"] = {name: value for name, value in sectors.items()
                               if re.fullmatch(r"nvme\d+n\d+|sd[a-z]+", name)}
zvols = {}
for root, _, files in os.walk("/dev/zvol"):
    for name in files:
        device = os.path.basename(os.path.realpath(os.path.join(root, name)))
        dataset = os.path.relpath(os.path.join(root, name), "/dev/zvol")
        if not re.search(r"-part\d+$", dataset) and device in sectors:
            zvols[dataset] = sectors[device]
out["zvol_sectors_written"] = zvols

smart = {}
for device in glob.glob("/dev/nvme[0-9]"):
    try:
        log = run("smartctl", "-j", "-A", device)["nvme_smart_health_information_log"]
        smart[os.path.basename(device)] = log["data_units_written"]
    except Exception as error:
        out["errors"].append(f"smartctl {device}: {error}")
out["nvme_data_units_written"] = smart


def rrd(path):
    """Return the day and week series of one RRD path."""
    result = {}
    for frame in ("day", "week"):
        try:
            result[frame] = run("pvesh", "get", path, "--timeframe", frame, "--cf", "AVERAGE",
                                "--output-format", "json")
        except Exception as error:
            out["errors"].append(f"{path} {frame}: {error}")
    return result


def volumes(path):
    """Return the names of the disks in a guest's config. A data disk can carry another id than its guest."""
    try:
        config = run("pvesh", "get", f"{path}/config", "--output-format", "json")
    except Exception as error:
        out["errors"].append(f"{path} config: {error}")
        return []
    found = (re.match(r"[\w.-]+:((?:vm|subvol|base)-\d+-disk-\d+)", str(value)) for value in config.values())
    return sorted({match.group(1) for match in found if match})


graphs = {node: {"type": "node", "series": rrd(f"/nodes/{node}/rrddata")}}
try:
    for res in run("pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json"):
        if res.get("node") == node and res.get("name", "").startswith(prefixes) and res.get("status") == "running":
            base = f"/nodes/{node}/{res['type']}/{res['vmid']}"
            graphs[res["name"]] = {"type": res["type"], "vmid": res["vmid"], "volumes": volumes(base),
                                   "series": rrd(f"{base}/rrddata")}
except Exception as error:
    out["errors"].append(f"cluster resources: {error}")
out["rrd"] = graphs
print(json.dumps(out))
'''


def run(args, stdin=None, timeout=180):
    """Return the standard output of a command; raise with its error text if it fails."""
    result = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f"{args[0]} exit {result.returncode}: {result.stderr.strip()[-300:]}")
    return result.stdout


def collect_host(host):
    """Return the measurement of one Proxmox host."""
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"root@{host}.{HOST_DOMAIN}",
               "python3 - " + ",".join(GUEST_PREFIXES)]
    return json.loads(run(command, stdin=REMOTE))


def collect_apiserver(context):
    """Return CPU, memory, start time and request total of the apiserver."""
    values = {"requests_total": 0.0}
    wanted = {"process_cpu_seconds_total": "cpu_s", "process_resident_memory_bytes": "rss_bytes",
              "process_start_time_seconds": "start"}
    for line in run(["kubectl", "--context", context, "get", "--raw", "/metrics"]).splitlines():
        name = line.split("{", 1)[0].split(" ", 1)[0]
        if name in wanted:
            values[wanted[name]] = float(line.rsplit(" ", 1)[1])
        elif name == "apiserver_request_total":
            values["requests_total"] += float(line.rsplit(" ", 1)[1])
    return values


def parse_processes(text):
    """Return {name: {pid, cpu_s, rss}} for etcd and kube-apiserver from `talosctl processes`."""
    found = {}
    for line in text.splitlines():
        for name in ("etcd", "kube-apiserver"):
            if f"/usr/local/bin/{name} " in line + " ":
                fields = line.split()
                # NODE PID STATE THREADS CPU-TIME VIRTMEM unit RESMEM unit LABEL COMMAND
                unit = {"kB": 1e3, "MB": 1e6, "GB": 1e9}[fields[8]]
                found[name] = {"pid": int(fields[1]), "cpu_s": float(fields[4]), "rss_bytes": float(fields[7]) * unit}
    return found


def collect_kubelets(context):
    """Return {node: {namespace/pod/container: {cpu_ns, start, working_set}}} of all nodes."""
    names = run(["kubectl", "--context", context, "get", "nodes", "-o", "name"]).split()
    nodes = {}
    for name in (entry.split("/", 1)[1] for entry in names):
        summary = json.loads(run(["kubectl", "--context", context, "get", "--raw",
                                  f"/api/v1/nodes/{name}/proxy/stats/summary"]))
        containers = {}
        for pod in summary.get("pods", []):
            ref = pod["podRef"]
            for item in pod.get("containers", []):
                containers[f"{ref['namespace']}/{ref['name']}/{item['name']}"] = {
                    "cpu_ns": item.get("cpu", {}).get("usageCoreNanoSeconds"),
                    "start": item.get("startTime"),
                    "working_set": item.get("memory", {}).get("workingSetBytes")}
        nodes[name] = containers
    return nodes


def main():
    """Collect every source and write one compressed JSON file."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--context", default="admin@qa-homelab")
    parser.add_argument("--talos-context", default="qa-homelab")
    parser.add_argument("--control-plane", default="10.7.8.122")
    parser.add_argument("--talosctl", default="talosctl")
    args = parser.parse_args()

    now = datetime.datetime.now().astimezone()
    data = {"label": args.label, "time": now.timestamp(), "iso": now.isoformat(timespec="seconds"),
            "hosts": {}, "errors": []}
    sources = [(host, lambda host=host: collect_host(host)) for host in HOSTS]
    sources.append(("apiserver", lambda: collect_apiserver(args.context)))
    talos = shlex.split(args.talosctl) + ["--context", args.talos_context, "-n", args.control_plane, "processes"]
    sources.append(("talos", lambda: parse_processes(run(talos))))
    sources.append(("kubelet", lambda: collect_kubelets(args.context)))
    for name, source in sources:
        try:
            result = source()
        except Exception as error:  # one unreachable source must not lose the others
            data["errors"].append(f"{name}: {error}")
            continue
        if name in HOSTS:
            data["hosts"][name] = result
            data["errors"].extend(f"{name}: {message}" for message in result.pop("errors", []))
        else:
            data[name] = result

    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, f"edge-{args.label}-{now:%Y%m%dT%H%M%S}.json.gz")
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump(data, handle, separators=(",", ":"))
    print(f"wrote {path} ({os.path.getsize(path) // 1024} KiB)")
    for error in data["errors"]:
        print(f"error: {error}", file=sys.stderr)
    return 1 if data["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
