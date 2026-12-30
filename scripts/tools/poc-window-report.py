#!/usr/bin/env python3
"""Compare two measurement windows of the Prometheus proof of concept: mean, p95, maximum and difference per metric.

Each window directory holds the sampler CSVs (poc-site-sampler.py, `*.csv`) and the edge files (poc-window-edge.py,
`edge-*.json.gz`). The window runs from the first edge labelled `start` to the last labelled `end`; override with
--from-a/--to-a. --exclude-a/-b drop a calendar day (local time) from the sampled and RRD metrics, for days listed in
the disturbance log; counter metrics are totals between the two edges and cannot drop a day (the table says so).

Sampled and RRD rows have mean, p95 and maximum; counter rows only a mean rate. A counter that restarted between the
edges (reboot, restarted process, remounted dataset) is printed as `reset`, a missing source as `n/a`, never as a value.

Usage: poc-window-report.py --a DIR --b DIR [--label-a A --label-b B1] [--from-a ISO --to-a ISO] [--exclude-a DATE]...
"""

import argparse
import datetime
import glob
import gzip
import json
import math
import os
import re
import sys

RESET = "reset"
GIB = 2 ** 30
# a gap of more than this many intervals between two samples is missing data, not one long interval
GAP_FACTOR = 3


def read_samples(directory):
    """Return rows (run, time, scope, cpu_s, mem_kib) of every CSV in directory; run identifies one sampler start."""
    rows = []
    for path in sorted(glob.glob(os.path.join(directory, "*.csv"))):
        run = None
        interval = 60.0
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("# run "):
                    fields = dict(item.split("=", 1) for item in line.split()[2:])
                    run = (path, fields["start"], fields["boot_id"])
                    interval = float(fields.get("interval", 60))
                    continue
                parts = line.strip().split(",")
                if line.startswith("#") or len(parts) < 4 or run is None:
                    continue
                try:
                    rows.append(((run, interval), float(parts[0]), parts[1], float(parts[2]), float(parts[3])))
                except ValueError:
                    continue
    return rows


def read_edges(directory):
    """Return the edge files of directory, oldest first."""
    edges = []
    for path in glob.glob(os.path.join(directory, "edge-*.json.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            edges.append(json.load(handle))
    return sorted(edges, key=lambda edge: edge["time"])


def percentile(values, share):
    """Return the nearest-rank percentile of a non-empty list."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def summarize(points):
    """Return (mean, p95, max) of [(value, weight)], or None without points."""
    if not points:
        return None
    total = sum(weight for _, weight in points)
    values = [value for value, _ in points]
    return sum(value * weight for value, weight in points) / total, percentile(values, 0.95), max(values)


def excluded(moment, days):
    """Return whether the local calendar day of an epoch time is in days."""
    return datetime.datetime.fromtimestamp(moment).date().isoformat() in days


def sample_metrics(rows, start, end, days):
    """Return {metric: (mean, p95, max)} from the sampler rows inside the window."""
    cpu = {}
    memory = {}
    last = {}
    for (run, interval), moment, scope, cpu_s, mem_kib in sorted(rows, key=lambda row: row[1]):
        if not start <= moment <= end or excluded(moment, days):
            continue
        memory.setdefault(scope, []).append((mem_kib / 1024 / 1024, 1))
        before = last.get((run, scope))
        last[(run, scope)] = (moment, cpu_s)
        if before is None:
            continue
        span = moment - before[0]
        if 0 < span <= GAP_FACTOR * interval and cpu_s >= before[1]:
            cpu.setdefault(scope, {})[(run, round(moment))] = ((cpu_s - before[1]) / span, span)
    metrics = {}
    for scope, points in cpu.items():
        metrics[f"{scope} CPU (cores)"] = summarize(list(points.values()))
    for scope, points in memory.items():
        metrics[f"{scope} memory (GiB)"] = summarize(points)
    sites = [scope for scope in cpu if scope not in ("container", "self") and not scope.endswith(".service")]
    rest = []
    for key, (value, weight) in cpu.get("container", {}).items():
        if all(key in cpu[scope] for scope in sites):
            rest.append((value - sum(cpu[scope][key][0] for scope in sites), weight))
    if sites and rest:
        metrics["container CPU not attributed to a site (cores)"] = summarize(rest)
    return metrics


def rrd_series(edges, name, start, end, days):
    """Return (step, {time: point}) of the finest RRD series of name that covers the window, or None."""
    by_step = {}
    for edge in edges:
        for host in edge.get("hosts", {}).values():
            entry = host.get("rrd", {}).get(name)
            for series in (entry or {}).get("series", {}).values():
                times = sorted(point["time"] for point in series)
                if len(times) < 2:
                    continue
                step = min(later - earlier for earlier, later in zip(times, times[1:]))
                target = by_step.setdefault(step, {})
                for point in series:
                    if start <= point["time"] <= end and point.get("cpu") is not None:
                        target[point["time"]] = point
    best = None
    for step in sorted(by_step):
        points = by_step[step]
        covered = len(points) * step / (end - start)
        if points and (best is None or covered > best[0]):
            best = (covered, step, points)
        if covered >= 0.9:
            break
    if best is None:
        return None
    points = {moment: point for moment, point in best[2].items() if not excluded(moment, days)}
    return best[1], points


def rrd_metrics(edges, start, end, days):
    """Return {metric: (mean, p95, max)} of the hosts and guests from the Proxmox RRD."""
    names = {}
    for edge in edges:
        for host in edge.get("hosts", {}).values():
            for name, entry in host.get("rrd", {}).items():
                names[name] = entry["type"]
    metrics = {}
    for name, kind in names.items():
        found = rrd_series(edges, name, start, end, days)
        if not found:
            continue
        step, points = found
        columns = {"CPU (cores)": lambda p: p["cpu"] * p["maxcpu"]}
        if kind == "node":
            columns["memory used (GiB)"] = lambda p: p["memused"] / GIB
            columns["load (1 min)"] = lambda p: p["loadavg"]
        else:
            columns["memory (GiB)"] = lambda p: p["mem"] / GIB
        for label, value in columns.items():
            values = []
            for point in points.values():
                try:
                    values.append((value(point), 1))
                except (KeyError, TypeError):
                    continue
            if values:
                metrics[f"RRD {name} {label}, {step // 60:.0f} min points"] = summarize(values)
    return metrics


def delta(first, second, same=True):
    """Return second - first, RESET if the counter restarted, None if a value is missing."""
    if first is None or second is None:
        return None
    if not same or second < first:
        return RESET
    return second - first


def total(values):
    """Sum counter deltas; RESET wins over a number, None if nothing was measured."""
    values = [value for value in values if value is not None]
    if not values:
        return None
    return RESET if RESET in values else sum(values)


def rate(value, seconds, scale):
    """Turn a delta into a per-second value times scale, keeping RESET and None."""
    return value if value is None or value == RESET else value / seconds * scale


def guest_writes(first, second, vmid, volumes=()):
    """Return the bytes written by the ZFS datasets and zvols of one guest between two host records, or None.

    volumes are the disk names of the guest's config; without them the datasets are matched by the guest's id.
    """
    names = "|".join(re.escape(volume) for volume in volumes)
    pattern = re.compile(rf"(^|/)({names})$" if names else rf"(^|/)(subvol|vm)-{vmid}-")
    # zvols: the block device counter; datasets (containers): the ZFS objset counter
    values = []
    zvols = [name for name in second.get("zvol_sectors_written", {}) if pattern.search(name)]
    for name in zvols:
        before = first.get("zvol_sectors_written", {}).get(name)
        values.append(delta(before, second["zvol_sectors_written"][name]))
    for name, after in second.get("zfs", {}).items():
        if pattern.search(name) and name not in zvols:
            before = first.get("zfs", {}).get(name)
            values.append(delta(before and before["nwritten"], after["nwritten"],
                                bool(before) and before["crtime"] == after["crtime"]))
    result = total(values)
    if result is None or result == RESET:
        return result
    return sum(value * (512 if index < len(zvols) else 1) for index, value in enumerate(values) if value is not None)


def counter_metrics(first, second):
    """Return {metric: value} computed from the difference of two edges."""
    seconds = second["time"] - first["time"]
    day = 86400 / 1e9  # bytes per second -> GB per day
    metrics = {}
    for name, after in second.get("hosts", {}).items():
        before = first.get("hosts", {}).get(name)
        if not before:
            metrics[f"{name} NVMe written (GB/day)"] = None
            continue
        same = before["boot_id"] == after["boot_id"]
        units = [delta(before["nvme_data_units_written"].get(dev), value, same)
                 for dev, value in after.get("nvme_data_units_written", {}).items()]
        metrics[f"{name} NVMe written, SMART (GB/day)"] = rate(total(units), seconds, 512000 * day)
        disks = [delta(before["disk_sectors_written"].get(dev), value, same)
                 for dev, value in after.get("disk_sectors_written", {}).items() if dev.startswith("nvme")]
        metrics[f"{name} NVMe written, diskstats (GB/day)"] = rate(total(disks), seconds, 512 * day)
        for guest, entry in after.get("rrd", {}).items():
            if entry["type"] != "node":
                written = RESET if not same else guest_writes(before, after, entry["vmid"], entry.get("volumes", ()))
                metrics[f"{guest} logical writes (GB/day)"] = rate(written, seconds, day)

    api_first, api_second = first.get("apiserver", {}), second.get("apiserver", {})
    same = api_first.get("start") == api_second.get("start")
    metrics["apiserver CPU (cores)"] = rate(delta(api_first.get("cpu_s"), api_second.get("cpu_s"), same), seconds, 1)
    metrics["apiserver requests (per s)"] = rate(
        delta(api_first.get("requests_total"), api_second.get("requests_total"), same), seconds, 1)
    etcd_first = first.get("talos", {}).get("etcd", {})
    etcd_second = second.get("talos", {}).get("etcd", {})
    metrics["etcd CPU (cores)"] = rate(
        delta(etcd_first.get("cpu_s"), etcd_second.get("cpu_s"), etcd_first.get("pid") == etcd_second.get("pid")),
        seconds, 1)
    for label, source, key in (("apiserver", "apiserver", None), ("etcd", "talos", "etcd")):
        values = [edge.get(source, {}).get(key, {}) if key else edge.get(source, {}) for edge in (first, second)]
        memory = [value["rss_bytes"] for value in values if value.get("rss_bytes") is not None]
        metrics[f"{label} memory, two edge readings (GiB)"] = sum(memory) / len(memory) / GIB if memory else None

    namespaces = {}
    skipped = 0
    before_all = {f"{node}/{key}": value for node, items in first.get("kubelet", {}).items()
                  for key, value in items.items()}
    for node, items in second.get("kubelet", {}).items():
        for key, after in items.items():
            before = before_all.get(f"{node}/{key}")
            if not before or before["start"] != after["start"] or None in (before["cpu_ns"], after["cpu_ns"]):
                skipped += 1
                continue
            namespace = key.split("/", 1)[0]
            namespaces[namespace] = namespaces.get(namespace, 0) + after["cpu_ns"] - before["cpu_ns"]
    for namespace, value in sorted(namespaces.items()):
        metrics[f"containers {namespace} CPU (cores)"] = value / 1e9 / seconds
    if first.get("kubelet") and second.get("kubelet"):
        metrics["containers new or restarted, not counted"] = skipped
    return metrics


def window(directory, start=None, end=None, days=()):
    """Return {metric: (mean, p95, max) or (value, None, None)} of one window directory."""
    edges = read_edges(directory)
    starts = [edge for edge in edges if edge["label"] == "start"]
    ends = [edge for edge in edges if edge["label"] == "end"]
    first = starts[0] if starts else None
    last = ends[-1] if ends else None
    rows = read_samples(directory)
    moments = [row[1] for row in rows]
    start = start or (first["time"] if first else min(moments, default=0))
    end = end or (last["time"] if last else max(moments, default=0))
    metrics = sample_metrics(rows, start, end, days)
    if end > start:
        metrics.update(rrd_metrics(edges, start, end, days))
    if first and last and last["time"] > first["time"]:
        for name, value in counter_metrics(first, last).items():
            metrics[name] = (value, None, None)
    return metrics


def show(value):
    """Format one table cell."""
    if value is None:
        return "n/a"
    if value == RESET:
        return RESET
    return f"{value:.3g}" if abs(value) < 1000 else f"{value:.0f}"


def table(first, second, label_a, label_b):
    """Return the comparison of two window results as a Markdown table."""
    lines = [f"| Metric | {label_a} mean | {label_a} p95 | {label_a} max | {label_b} mean | {label_b} p95 "
             f"| {label_b} max | Difference of means |", "| --- |" + " --- |" * 7]
    for name in sorted(set(first) | set(second)):
        a = first.get(name) or (None, None, None)
        b = second.get(name) or (None, None, None)
        numbers = all(isinstance(value, (int, float)) for value in (a[0], b[0]))
        difference = show(b[0] - a[0]) if numbers else "n/a"
        cells = [show(value) for value in a] + [show(value) for value in b]
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {difference} |")
    return "\n".join(lines)


def parse_time(value):
    """Return epoch seconds from an ISO 8601 time; without an offset it is local time."""
    return datetime.datetime.fromisoformat(value).timestamp()


def main():
    """Read both windows and print the table."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    for side in ("a", "b"):
        parser.add_argument(f"--{side}", required=True, help="window directory")
        parser.add_argument(f"--label-{side}", default=side.upper())
        parser.add_argument(f"--from-{side}", type=parse_time)
        parser.add_argument(f"--to-{side}", type=parse_time)
        parser.add_argument(f"--exclude-{side}", action="append", default=[], metavar="YYYY-MM-DD")
    args = parser.parse_args()
    results = [window(getattr(args, side), getattr(args, f"from_{side}"), getattr(args, f"to_{side}"),
                      set(getattr(args, f"exclude_{side}"))) for side in ("a", "b")]
    print(table(results[0], results[1], args.label_a, args.label_b))
    if args.exclude_a or args.exclude_b:
        print(f"\nExcluded days: {args.label_a} {args.exclude_a}, {args.label_b} {args.exclude_b} "
              "(sampled and RRD rows only; counter rows are totals between the edges).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
