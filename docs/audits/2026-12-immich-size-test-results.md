---
date: 2026-12-08 (write-up), measurements 2026-11-26 to 2026-12-08
status: Two external library imports measured, the second with face detection and OCR still running when written — remote machine learning, 4K videos and the concurrency experiments are outstanding, so the recommendation is preliminary
scope: processing rates, resource use and generated data of two external library imports in qa, and what they mean for the full library. It does not cover placement across the Proxmox hosts, the steady state after the import or prod sizing decisions
origin: Claude (Claude Code), read-only access to the qa cluster (kubectl get, top, logs, exec for cgroup files and stat, SELECT queries, Valkey queue lengths) and to the Proxmox API (rrddata). The owner started both imports
tracking: https://github.com/isejalabs/homelab/issues/2147, related https://github.com/isejalabs/homelab/issues/2148 and https://github.com/isejalabs/homelab/issues/2149
preceding-record: 2026-11-immich-size-test-baseline.md
---

# Immich size test, import runs in `qa` — 2026-12-08

## Result

- **Machine learning sets the duration for images that are not RAW.** With a limit of 1.5 CPU it handles about 30–35 faces and OCR results a minute, while the server made 80–100 previews a minute from JPEG and JPEG XL files.
- **RAW files are the slow case:** about 10 previews a minute and about 110 MB of temporary writes to the worker disk per NEF.
- **The server held with 3.5 CPU and 5 Gi** in the first run (no restart, no OOM kill). In the second run it restarted; the last restart was examined and came with an unreachable database, not with memory.
- **Generated data is small for images:** about 0.45 MB per image for preview and thumbnail, about 17–23 KB of database per asset. Transcoded video stays the uncertain item.
- **Not comparable one to one:** between the two runs the CPU type of the `qa` VMs and of the NAS VM `fiona` changed, and the machine learning pod moved to another worker.

## Setup

| Item | Run 1, 2026-11-26 | Run 2, 2026-12-08 |
| --- | --- | --- |
| Import | one year (2022) of the library, RAW included by mistake | rendered camera images (JPEG XL) |
| Server | 3.5 CPU, 5 Gi, `qa-work-04` (4 vCPU, 8 GiB, `pve6`) | same |
| Machine learning | 1.5 CPU, 3 Gi, `qa-work-03` (2 vCPU, `pve5`) | 1.5 CPU, 3 Gi, `qa-work-01` (2 vCPU, `pve1`) |
| Job concurrency | metadata 2, thumbnails 2, smart search 1, face detection 1, OCR 1, video 1 | same |
| CPU type of the VMs | `x86-64-v2` model on the workers, `x86-64-v3` on `fiona` | `host` on both |
| Originals | NFS from `fiona`, read-only | same |

## Run 1: 8,400 files, 171 GB

Started 2026-11-26 20:10:32 UTC, last face detection 02:33 UTC: **6 h 23 min**. Folder crawl 2 s, asset rows after 15 s, metadata of all files after 73 min, all previews after 6 h 17 min.

| Type | Files | Size | Previews per minute |
| --- | --- | --- | --- |
| NEF (36 MP) | 2,581 | 116.7 GB | 9.5–10, also when running alone |
| HEIC | 1,946 | 4.3 GB | about 38, shared with other jobs |
| JPEG (8 DNG included) | 3,514 | 12.9 GB | about 80, shared with other jobs |
| Video | 359 | 37.4 GB | see below |

- **Video:** 159 videos (6.9 GB, 92 minutes of footage) were transcoded in 69 minutes next to other jobs, the output was about 8.8 GB, larger than the source. 200 videos (30.5 GB) needed no transcode. No 4K source was in the set.
- **Machine learning:** face detection followed the JPEG previews with a median delay of 47 minutes.
- **Resources:** server CPU up to 1.9 cores as an hourly average (peaks at the 3.5 limit), anonymous memory at most 3.3 GiB, the cgroup at its 5 GiB limit with page cache. Machine learning at most 1.1 GiB. Hourly values: [`data/2026-11-immich-import-2022-samples-hourly.tsv`](data/2026-11-immich-import-2022-samples-hourly.tsv) (from 21:01 UTC), previews per type: [`data/2026-11-immich-import-2022-previews-hourly.tsv`](data/2026-11-immich-import-2022-previews-hourly.tsv).
- **Database and Valkey:** PostgreSQL averaged 47–134 millicores per hour with at most 0.76 GiB, Valkey stayed around 20–30 millicores and 20 MiB.
- **Idle, after the import:** server 4–42 millicores on average with 1.5–1.9 GiB anonymous memory, machine learning 3–54 millicores with 0.7–0.9 GiB, PostgreSQL 14–20 millicores with about 0.75 GiB.
- **NFS and disk:** in one 60 s reading at 21:00 UTC the server read 24 MB/s with 168 `READ` operations a second at 32 ms on average, and its cgroup I/O pressure was about 64 %. In the NEF phase the worker wrote 13–18 MB/s to its own disk (temporary files of the image library), in the JPEG phase 2.5–4.4 MB/s.
- **Proxmox hosts:** `pve4` (host of `fiona`) was at 91–93 % CPU in the two hours before the import and at 75–94 % during it, so the saturation was not caused by the import. `pve6` stayed between 18 and 29 %.
- **Generated files:** about 12.6 GB (97 % of the files measured, the rest extrapolated), images about 0.46 MB each. That is 7 % of the originals, below the 10–20 % of the Immich documentation.
- **Excluding files after the scan has started does not save work:** the exclusion patterns for RAW were saved after the crawl. The nightly scan moved the 2,581 NEF assets to the trash, and 1,406 of their previews were still generated after that.

## Run 2: 19,264 JPEG XL renditions, 41.6 GB

2.2 MB and 9.8 MP on average. Asset rows between 15:26:58 and 15:28:04 UTC on 2026-12-08.

| Stage | State at 20:55 UTC |
| --- | --- |
| Metadata | done 18:56 UTC, about 92 a minute |
| Previews and thumbnails | done 20:14 UTC, 4 h 46 min, 67 a minute overall and about 100 a minute once metadata had finished |
| Smart search | 14,521 of 19,264 |
| Face detection | 7,945 of 19,264, about 1,900 an hour |
| OCR | 8,295 of 19,264, about 1,900 an hour |

- **Expected end:** about 03:00 UTC on 2026-12-09 at the measured rate, so about 11.5 hours in total. This is an estimate, not a measurement.
- **Server not CPU-bound:** `qa-work-04` used 23–52 % of its 4 vCPU as hourly averages and wrote nothing to its disk. The thumbnail concurrency of 2 is the likely limit (inferred, not tested).
- **Machine learning:** 1.34 of 1.5 CPU in one reading, its node at 96 %.
- **Interruption:** the database pod was recreated at 18:19 UTC (cause not determined). The server pod shows 7 restarts. The last one, at 18:20 UTC, ended with exit code 1 and `EHOSTUNREACH` on the database port; when the other six happened and why was not examined. The preview rate dipped from 18:00 to 18:30.
- **Generated files:** 8.5 GB for all 19,264 assets (preview 424 KB, thumbnail 18 KB on average), 20 % of the originals.
- **NFS and hosts:** the worker received 2–7 MB/s as hourly averages. `fiona` used 11–27 % CPU, `pve4` 63–95 %, `pve1` 62–78 %, `pve6` (host of the server) 12–27 %.

Hourly values: [`data/2026-12-immich-import-renditions-hourly.tsv`](data/2026-12-immich-import-renditions-hourly.tsv).

## Database

912 MB with 53,927 assets on 2026-12-08, face detection of run 2 not finished. About 0.1 GB of it is geodata that does not grow. `smart_search` (266 MB) and `face_search` (254 MB) are the largest tables.

## Extrapolation

Rough: rates from a single run each, with the settings above.

| Item | Figure | Basis |
| --- | --- | --- |
| 10,000 rendered images | about 5 h, 4.4 GB of cache | run 2, machine learning rate |
| 68,000 library images that are not RAW | about 35 h | machine learning rate of about 32 a minute |
| 38,658 RAW files | about 64 h and 4 TB of temporary writes | run 1, measured before the CPU type change |
| Previews and thumbnails, 106,700 library images | about 48 GB | 0.45 MB per image |
| Renditions on top of the library | 0.44 MB per rendition | run 2 |
| Database, 111,375 assets | 2–2.5 GB | 17–23 KB per asset |
| Encoded video | not extrapolable | no 4K source measured, see the baseline audit |

## Preliminary recommendation

Input for [#2148](https://github.com/isejalabs/homelab/issues/2148) and [#2149](https://github.com/isejalabs/homelab/issues/2149), to be confirmed by the outstanding tests.

- **Server:** keep a memory limit of at least 5 Gi for a bulk import. A `qa` worker of 6 GiB has about 5.3 GiB allocatable, so the server needs a larger node while importing.
- **Machine learning:** the place to add CPU for the bulk run, as a larger node or as remote machine learning. The memory limit of 3 Gi is ample (at most 1.3 GiB seen).
- **Database volume:** the 10 Gi of the cluster manifest are enough.
- **Cache dataset:** about 60 GB for the library images and the 19,264 renditions, plus the transcodes, which dominate and depend on the transcode policy.
- **Import strategy:** exclude RAW files before the first scan if the renditions are what the library should show; the RAW files alone would take almost twice as long as all other images together (about 64 h against 35 h) and cause most of the disk writes.

## Outstanding

- The end of run 2.
- Untranscoded 4K videos.
- Higher job concurrency and CPU for machine learning, and remote machine learning for comparison.
- Resource use at idle with the full set, and the removal of the test data from `qa`.
