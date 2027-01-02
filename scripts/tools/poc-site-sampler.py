#!/usr/bin/env python3
"""CPU and memory per Checkmk site, run as root inside the container that hosts the sites.

Part of the kube-prometheus-stack proof of concept (docs/plans/2026-12-kube-prometheus-stack-poc.md). Run it as a
transient systemd unit with a fixed end time; it writes one CSV and changes nothing else.

CPU: a Checkmk site starts thousands of short check processes, which a sample of the live processes would miss. The
kernel adds the CPU time of a reaped child to its parent (cutime, cstime), so the sum of utime+stime+cutime+cstime over
all processes of the site user grows by exactly the CPU the site used, including children that lived between two scans.
The one exception is a member whose reaper is not a member (a daemon reparented to init, a job started by root): its
last seen total is added back, so only the time after the last scan is lost. That rest, and work that no site process
reaps, shows up as the difference to the container's own cgroup counter.
A process that lives shorter than --scan and is reaped outside its site is lost entirely: with a 5 s scan the sites
reached 87 % of their services' cgroups, with 1 s 99.5 % (about 0.007 cores for the sampler), hence the default of 1 s.

Output rows: time, scope, cpu_s, mem_kib, procs, lost_s, clamped_s
  scope       a site user, `container` (cgroup cpu.stat and memory.current), a systemd unit of --cgroups (its cgroup,
              the name ends in .service) or `self` (this sampler). The units that hold the site processes (omd.service,
              cron.service) check the accounting: the sites together should come close to them
  cpu_s       cumulative CPU seconds since the start of the run (container: since the container started)
  mem_kib     PSS of the site's processes; memory.current for the container; RSS for the sampler
  lost_s      cumulative seconds added back for members reaped outside the site
  clamped_s   cumulative seconds by which the site sum dropped beyond that and was ignored (should stay near 0)
A `# run` comment line starts each run and carries the boot id, so a restart or reboot is not read as a value.

Usage: poc-site-sampler.py --users a_site,b_site --output FILE --until 2027-01-11T00:00:00+01:00
       [--cgroups system.slice/omd.service,system.slice/cron.service] [--scan 1] [--interval 60] [--max-mb 20]
"""

import argparse
import datetime
import os
import pwd
import signal
import sys
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")
CGROUP = "/sys/fs/cgroup"


def read(path):
    """Return the content of a file as text."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def boot_id():
    """Return the kernel's boot id."""
    return read("/proc/sys/kernel/random/boot_id").strip()


def parse_stat(text):
    """Return (ppid, start, cpu_ticks) from the content of /proc/<pid>/stat; cpu includes reaped children."""
    fields = text[text.rindex(")") + 2:].split()
    return int(fields[1]), int(fields[19]), sum(int(value) for value in fields[11:15])


def scan(uids):
    """Return {pid: (ppid, start, ticks, uid)} of every process whose real uid is one of uids."""
    found = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            status = read(f"/proc/{name}/status")
            uid = int(status.split("\nUid:\t", 1)[1].split()[0])
            if uid not in uids:
                continue
            ppid, start, ticks = parse_stat(read(f"/proc/{name}/stat"))
        except (OSError, IndexError, ValueError):
            continue
        found[int(name)] = (ppid, start, ticks, uid)
    return found


def account(previous, current, uid):
    """Return (delta, lost, clamped) in ticks for the processes of uid between two scans.

    delta is what to add to the site's cumulative counter. lost is the part of it that was added back because a
    vanished process was reaped outside the site, clamped is a remaining drop of the sum that was ignored.
    """
    before = {pid: row for pid, row in previous.items() if row[3] == uid}
    now = {pid: row for pid, row in current.items() if row[3] == uid}
    # the same pid with another start time is a new process
    gone = {pid: row for pid, row in before.items() if pid not in now or now[pid][1] != row[1]}
    lost = 0
    for row in gone.values():
        parent = row[0]
        seen = set()
        # walk up vanished ancestors: their totals end up wherever the first survivor is
        while parent in gone and parent not in seen:
            seen.add(parent)
            parent = gone[parent][0]
        if parent not in now:
            lost += row[2]
    delta = sum(row[2] for row in now.values()) - sum(row[2] for row in before.values()) + lost
    if delta < 0:
        return 0, lost, -delta
    return delta, lost, 0


def pss_kib(pid):
    """Return the proportional set size of a process in KiB, 0 if it is gone."""
    try:
        for line in read(f"/proc/{pid}/smaps_rollup").splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def cgroup_usage(path=""):
    """Return (cpu seconds, memory KiB) of a cgroup below the container's own; without a path the container itself."""
    usage = dict(line.split() for line in read(f"{CGROUP}/{path}/cpu.stat").splitlines())
    try:
        memory = int(read(f"{CGROUP}/{path}/memory.current")) // 1024
    except OSError:
        memory = 0
    return int(usage["usage_usec"]) / 1e6, memory


def self_usage():
    """Return (cpu seconds, RSS KiB) of this sampler."""
    times = os.times()
    rss = 0
    for line in read("/proc/self/status").splitlines():
        if line.startswith("VmRSS:"):
            rss = int(line.split()[1])
    return times.user + times.system, rss


def parse_time(value):
    """Return epoch seconds from an epoch number or an ISO 8601 time with offset."""
    try:
        return float(value)
    except ValueError:
        moment = datetime.datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise SystemExit(f"time without offset: {value}")
        return moment.timestamp()


def main():
    """Scan until the end time and append a row per scope every interval."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--users", required=True, help="site users, comma separated")
    parser.add_argument("--output", required=True)
    parser.add_argument("--until", required=True, type=parse_time)
    parser.add_argument("--cgroups", default="system.slice/omd.service,system.slice/cron.service",
                        help="systemd cgroups recorded for comparison, relative to the container's cgroup")
    parser.add_argument("--scan", type=float, default=1)
    parser.add_argument("--interval", type=float, default=60)
    parser.add_argument("--max-mb", type=float, default=20)
    args = parser.parse_args()

    sites = {pwd.getpwnam(name).pw_uid: name for name in args.users.split(",")}
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(True))
    ticks = dict.fromkeys(sites, 0)
    lost = dict.fromkeys(sites, 0)
    clamped = dict.fromkeys(sites, 0)
    previous = scan(set(sites))

    with open(args.output, "a", encoding="utf-8") as out:
        out.write(f"# run start={time.time():.0f} boot_id={boot_id()} scan={args.scan} interval={args.interval}\n")
        out.write("# time,scope,cpu_s,mem_kib,procs,lost_s,clamped_s\n")
        next_row = time.time()
        while time.time() < args.until and not stop:
            current = scan(set(sites))
            for uid in sites:
                delta, gone, dropped = account(previous, current, uid)
                ticks[uid] += delta
                lost[uid] += gone
                clamped[uid] += dropped
            previous = current
            now = time.time()
            if now >= next_row:
                next_row += args.interval
                if out.tell() > args.max_mb * 1024 * 1024:
                    print(f"output is over {args.max_mb} MB, stopping", file=sys.stderr)
                    return
                for uid, name in sites.items():
                    pids = [pid for pid, row in current.items() if row[3] == uid]
                    memory = sum(pss_kib(pid) for pid in pids)
                    out.write(f"{now:.0f},{name},{ticks[uid] / CLK_TCK:.2f},{memory},{len(pids)},"
                              f"{lost[uid] / CLK_TCK:.2f},{clamped[uid] / CLK_TCK:.2f}\n")
                others = [("container", cgroup_usage()), ("self", self_usage())]
                for path in args.cgroups.split(","):
                    if os.path.isdir(f"{CGROUP}/{path}"):
                        others.append((os.path.basename(path), cgroup_usage(path)))
                for scope, (cpu, memory) in others:
                    out.write(f"{now:.0f},{scope},{cpu:.2f},{memory},,,\n")
                out.flush()
            time.sleep(max(0.0, min(args.scan, args.until - time.time())))


if __name__ == "__main__":
    main()
