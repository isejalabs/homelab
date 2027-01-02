#!/usr/bin/env python3
"""Tests of the sampler's CPU accounting and of the window report, on generated fixtures.

Usage: python3 scripts/tools/test-poc-window.py
"""

import gzip
import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    """Import a script of this folder although its name has dashes."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sampler = load("poc-site-sampler")
report = load("poc-window-report")
edge = load("poc-window-edge")


class Accounting(unittest.TestCase):
    """CPU accounting across process exits; rows are {pid: (ppid, start, ticks, uid)}."""

    def test_short_lived_child_is_counted_through_its_parent(self):
        before = {10: (1, 100, 50, 7)}
        after = {10: (1, 100, 80, 7)}  # a child lived and was reaped between the scans
        self.assertEqual(sampler.account(before, after, 7), (30, 0, 0))

    def test_reaped_child_is_not_counted_twice(self):
        before = {10: (1, 100, 50, 7), 11: (10, 101, 20, 7)}
        after = {10: (1, 100, 75, 7)}  # 20 of the child plus 5 new
        self.assertEqual(sampler.account(before, after, 7), (5, 0, 0))

    def test_daemon_reaped_by_init_is_added_back(self):
        before = {10: (1, 100, 50, 7), 11: (1, 101, 40, 7)}
        after = {10: (1, 100, 60, 7)}
        self.assertEqual(sampler.account(before, after, 7), (10, 40, 0))

    def test_vanished_chain_ending_outside_the_site_is_added_back(self):
        before = {20: (1, 1, 30, 7), 21: (20, 2, 5, 7)}
        self.assertEqual(sampler.account(before, {}, 7), (0, 35, 0))

    def test_reused_pid_is_a_new_process(self):
        before = {10: (1, 100, 50, 7)}
        after = {10: (1, 200, 3, 7)}
        self.assertEqual(sampler.account(before, after, 7), (3, 50, 0))

    def test_other_users_are_ignored(self):
        before = {10: (1, 100, 50, 8)}
        self.assertEqual(sampler.account(before, {}, 7), (0, 0, 0))

    def test_processes_of_talos(self):
        text = ("NODE PID STATE THREADS CPU-TIME VIRTMEM RESMEM LABEL COMMAND\n"
                "10.0.0.1 858 S 13 672.89 12 GB 181 MB system_u:system_r:etcd_t:s0 /usr/local/bin/etcd --advertise x\n")
        self.assertEqual(edge.parse_processes(text)["etcd"], {"pid": 858, "cpu_s": 672.89, "rss_bytes": 181e6})


def write_samples(directory, rows, name="samples.csv"):
    """Write a sampler CSV; rows are (time, scope, cpu_s, mem_kib), None starts a new run."""
    with open(os.path.join(directory, name), "w", encoding="utf-8") as out:
        out.write("# run start=0 boot_id=x scan=5 interval=60\n")
        for row in rows:
            if row is None:
                out.write("# run start=999 boot_id=y scan=5 interval=60\n")
                continue
            out.write(f"{row[0]},{row[1]},{row[2]},{row[3]},1,0,0\n")


def write_edge(directory, label, moment, boot="b", cpu_s=100.0, units=1000, crtime=1, nwritten=0):
    """Write an edge file with one host, one container guest and the apiserver counters."""
    data = {"label": label, "time": moment, "hosts": {"pveX": {
        "boot_id": boot, "nvme_data_units_written": {"nvme0": units}, "disk_sectors_written": {},
        "zfs": {"tank/subvol-101-disk-0": {"crtime": crtime, "nwritten": nwritten}},
        "zvol_sectors_written": {},
        "rrd": {"ct": {"type": "lxc", "vmid": 101, "series": {"week": [
            {"time": moment - 60 * index, "cpu": 0.5, "maxcpu": 4, "mem": 2 ** 30} for index in range(3)]}}}}},
        "apiserver": {"cpu_s": cpu_s, "start": 1, "requests_total": cpu_s * 10, "rss_bytes": 2 ** 30}}
    with gzip.open(os.path.join(directory, f"edge-{label}-{moment}.json.gz"), "wt") as out:
        json.dump(data, out)


class Report(unittest.TestCase):
    """The window report on generated windows."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = self.temp.name

    def tearDown(self):
        self.temp.cleanup()

    def test_sampled_cpu_memory_and_unattributed_rest(self):
        rows = []
        for minute in range(5):
            moment = 1000 + 60 * minute
            rows += [(moment, "a_site", 6 * minute, 1048576), (moment, "container", 30 * minute, 2097152),
                     (moment, "omd.service", 9 * minute, 1024)]
        write_samples(self.directory, rows)
        metrics = report.window(self.directory)
        self.assertAlmostEqual(metrics["a_site CPU (cores)"][0], 0.1)
        self.assertAlmostEqual(metrics["container CPU (cores)"][0], 0.5)
        self.assertAlmostEqual(metrics["container CPU not attributed to a site (cores)"][0], 0.4)
        self.assertAlmostEqual(metrics["a_site memory (GiB)"][2], 1.0)

    def test_missing_samples_and_restarts_are_not_values(self):
        write_samples(self.directory, [(1000, "a_site", 100, 1), (1060, "a_site", 106, 1), (2000, "a_site", 200, 1),
                                       None, (2060, "a_site", 3, 1), (2120, "a_site", 9, 1)])
        mean, _, maximum = report.window(self.directory)["a_site CPU (cores)"]
        self.assertAlmostEqual(mean, 0.1)
        self.assertAlmostEqual(maximum, 0.1)

    def test_counters(self):
        write_edge(self.directory, "start", 1000, cpu_s=100.0, units=1000, nwritten=0)
        write_edge(self.directory, "end", 1000 + 86400, cpu_s=100.0 + 8640, units=3000, nwritten=2 * 10 ** 9)
        metrics = report.window(self.directory)
        self.assertAlmostEqual(metrics["apiserver CPU (cores)"][0], 0.1)
        self.assertAlmostEqual(metrics["pveX NVMe written, SMART (GB/day)"][0], 2000 * 512000 / 1e9)
        self.assertAlmostEqual(metrics["ct logical writes (GB/day)"][0], 2.0)

    def test_reboot_and_remount_are_reset(self):
        write_edge(self.directory, "start", 1000, boot="a", cpu_s=500.0, nwritten=5)
        write_edge(self.directory, "end", 90000, boot="b", cpu_s=10.0, nwritten=9)
        metrics = report.window(self.directory)
        self.assertEqual(metrics["pveX NVMe written, SMART (GB/day)"][0], report.RESET)
        self.assertEqual(metrics["ct logical writes (GB/day)"][0], report.RESET)
        self.assertEqual(metrics["apiserver CPU (cores)"][0], report.RESET)
        self.assertEqual(metrics["etcd CPU (cores)"][0], None)
        write_edge(self.directory, "start", 1000, crtime=1)
        write_edge(self.directory, "end", 90000, crtime=2, nwritten=9)
        self.assertEqual(report.window(self.directory)["ct logical writes (GB/day)"][0], report.RESET)

    def test_data_disk_with_another_id_is_counted_from_the_config(self):
        first = {"zvol_sectors_written": {"tank/vm-101-disk-0": 0, "tank/vm-1010-disk-1": 0}}
        second = {"zvol_sectors_written": {"tank/vm-101-disk-0": 1, "tank/vm-1010-disk-1": 10}}
        volumes = ["vm-101-disk-0", "vm-1010-disk-1"]
        self.assertEqual(report.guest_writes(first, second, 101, volumes), 11 * 512)
        self.assertEqual(report.guest_writes(first, second, 101), 512)

    def test_table_handles_reset_and_missing(self):
        out = report.table({"x": (report.RESET, None, None)}, {"y": (1.0, 2.0, 3.0)}, "A", "B")
        self.assertIn("| x | reset | n/a | n/a | n/a | n/a | n/a | n/a |", out)
        self.assertIn("| y | n/a | n/a | n/a | 1 | 2 | 3 | n/a |", out)


if __name__ == "__main__":
    unittest.main()
