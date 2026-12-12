---
date: 2026-12-12 (write-up), measurements 2026-11-26 to 2026-12-12
status: Three external library imports measured, the third not complete and its open jobs no longer queued; remote machine learning, 4K transcoding and the concurrency experiments are outstanding, so the recommendation is preliminary
scope: processing rates, resource use and generated data of three external library imports in qa, and what they mean for the full library. It does not cover placement across the Proxmox hosts, the steady state after the import or prod sizing decisions
origin: Claude (Claude Code), read-only access to the qa cluster (kubectl get, top, logs, exec for cgroup files and stat, SELECT queries, Valkey queue lengths) and to the Proxmox API (rrddata, runs 1 and 2). The owner started the imports
tracking: https://github.com/isejalabs/homelab/issues/2147, related https://github.com/isejalabs/homelab/issues/2148 and https://github.com/isejalabs/homelab/issues/2149
preceding-record: 2026-11-immich-size-test-baseline.md
---

# Immich size test, import runs in `qa` — 2026-12-12

## Result

- **Machine learning sets the duration for images that are not RAW.** With a limit of 1.5 CPU it handles about 25–35 faces and OCR results a minute, while the server made 67–100 previews a minute.
- **RAW files are the slow case:** about 10 previews a minute and about 110 MB of temporary writes to the worker disk per NEF.
- **The server held with 3.5 CPU and 5 Gi** in the first and third run (no OOM kill). In the third run it ran at the memory limit with page cache. In the second run it restarted; the last restart was examined and came with an unreachable database, not with memory.
- **Generated data is small for images:** about 0.45 MB per image for preview and thumbnail, about 17–23 KB of database per asset. Transcoded video stays the uncertain item.
- **A recreated Valkey pod drops the queued jobs.** In the third run a Renovate update of the Valkey image did that, and 77,969 of 186,163 assets still had no face detection a day later.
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

Run 3 used the settings of run 2, on the same workers.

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

| Stage | State at 20:55 UTC on 2026-12-08 |
| --- | --- |
| Metadata | done 18:56 UTC, about 92 a minute |
| Previews and thumbnails | done 20:14 UTC, 4 h 46 min, 67 a minute overall and about 100 a minute once metadata had finished |
| Smart search | 14,521 of 19,264 |
| Face detection | 7,945 of 19,264, about 1,900 an hour |
| OCR | 8,295 of 19,264, about 1,900 an hour |

- **End:** 99 % of the OCR results were there at 04:45 UTC and 99 % of the face detection at 07:58 UTC on 2026-12-09. Run 3 had started at 22:13 UTC and shared the queues, so this is not the duration of run 2 alone.
- **Server not CPU-bound:** `qa-work-04` used 23–52 % of its 4 vCPU as hourly averages and wrote nothing to its disk. The thumbnail concurrency of 2 is the likely limit (inferred, not tested).
- **Machine learning:** 1.34 of 1.5 CPU in one reading, its node at 96 %.
- **Interruption:** the database pod was recreated at 18:19 UTC (cause not determined). The server pod shows 7 restarts. The last one, at 18:20 UTC, ended with exit code 1 and `EHOSTUNREACH` on the database port; when the other six happened and why was not examined. The preview rate dipped from 18:00 to 18:30.
- **Generated files:** 8.5 GB for all 19,264 assets (preview 424 KB, thumbnail 18 KB on average), 20 % of the originals.
- **NFS and hosts:** the worker received 2–7 MB/s as hourly averages. `fiona` used 11–27 % CPU, `pve4` 63–95 %, `pve1` 62–78 %, `pve6` (host of the server) 12–27 %.

Hourly values: [`data/2026-12-immich-import-renditions-hourly.tsv`](data/2026-12-immich-import-renditions-hourly.tsv).

## Run 3: bulk import of the libraries

Asset rows of two new libraries between 22:13 and 22:21 UTC on 2026-12-08 (121,409 assets), and the one-year library of run 1 grew from 5,811 to 33,718 assets. No RAW files were in it. Two of the libraries had 8,578 assets each marked offline by a scan on 2026-12-09.

The external libraries then held 157,235 active assets with 1.59 TB, the renditions of run 2 included; 28,928 uploads (0.11 TB) came on top. **The libraries overlap:** by file name and size only 92,002 of the external assets are distinct, so many files were probably processed twice (contents not compared).

| External assets by type | Files | Size |
| --- | --- | --- |
| JPEG | 96,563 | 353 GB |
| HEIC | 31,353 | 68 GB |
| JPEG XL (run 2) | 19,264 | 42 GB |
| MP4 and MOV | 9,177 | 1,126 GB |
| PNG | 542 | 0.5 GB |

| Stage | Rate measured | Window (UTC) |
| --- | --- | --- |
| Metadata | about 7,400 an hour, very uneven (0 to 17,000) | 2026-12-08 22:00 to 2026-12-09 19:00 |
| Previews | about 4,000 an hour (67 a minute) | 2026-12-09 05:00 to 2026-12-10 03:00 |
| Face detection | about 1,650 an hour (28 a minute) | 2026-12-09 10:00 to 2026-12-10 12:00 |
| OCR | about 1,500 an hour (25 a minute) | same |

- **Resources (first 15 h):** server 0.6–3.0 cores as hourly averages with peaks at the 3.5 limit, anonymous memory at most 2.8 GiB, the cgroup at its 5 GiB limit with page cache (166,342 limit events, no OOM kill). Machine learning at most 1.3 GiB, its worker at a median 90 % CPU. PostgreSQL at most 0.8 GiB, Valkey at most 155 MiB of its 256 Mi limit.
- **Pauses:** there are hours without previews or without any processing, the longest from 01:00 to 20:00 UTC on 2026-12-11. The cause was not examined.
- **Restarts:** the server pod was replaced by a rollout restart at 09:53 UTC on 2026-12-09. Database, machine learning and Valkey pods were recreated between 06:50 and 07:15 UTC on 2026-12-12, the server pod again at 18:53 UTC; the cause was not examined.
- **State at about 20:30 UTC on 2026-12-12:** all job queues empty. Of 186,163 active assets 16,960 had no preview (12,726 images, 4,234 videos), 77,969 no face detection, 78,189 no OCR and 44,984 no smart search.
- **Why the jobs are gone:** Valkey keeps the queues in an `emptyDir` without persistence, so a recreated pod starts empty. The Renovate update of the Valkey image digest ([#2611](https://github.com/isejalabs/homelab/pull/2611)) was merged at 21:50 UTC on 2026-12-11, the new pod was created at 22:07, and the last OCR result is from 22:08. The pod was recreated again at 06:50 UTC on 2026-12-12. Between 00:00 and 02:00 UTC on 2026-12-12 about 7,500 previews were still made, probably by the nightly task for missing thumbnails (not verified), but no face detection or OCR followed, and until 20:30 UTC the open jobs were not queued again. How many jobs were queued when the pod was replaced is not known, and whether some assets failed rather than waited was not examined.
- **4K video:** 139 videos of 4K (386 GB) are in the libraries. 4 have a transcode, 102 a preview but no transcode, 33 neither, so the size of 4K transcodes is still not measured.

Hourly values: [`data/2026-12-immich-import-bulk-hourly.tsv`](data/2026-12-immich-import-bulk-hourly.tsv) (counts from the database, the first hours include the rest of run 2) and [`data/2026-12-immich-import-bulk-samples-hourly.tsv`](data/2026-12-immich-import-bulk-samples-hourly.tsv) (resources until 13:00 UTC on 2026-12-09).

## Database

912 MB with 53,927 assets on 2026-12-08, 2.3 GB with 203,319 asset rows on 2026-12-12 while machine learning was incomplete. About 0.1 GB of it is geodata that does not grow. `smart_search` (826 MB) and `face_search` (808 MB) are the largest tables. With machine learning complete the database would be about 3.2 GB (estimate).

## Extrapolation

Rough: rates from a single run each, with the settings above. The counts of the library itself are the ones of the baseline audit.

| Item | Figure | Basis |
| --- | --- | --- |
| 10,000 rendered images | about 5 h, 4.4 GB of cache | run 2, machine learning rate |
| 68,000 library images that are not RAW | about 35–40 h | machine learning rate of 28–32 a minute (runs 2 and 3) |
| 38,658 RAW files | about 64 h and 4 TB of temporary writes | run 1, measured before the CPU type change |
| Previews and thumbnails, 106,700 library images | about 48 GB | 0.45 MB per image |
| Renditions on top of the library | 0.44 MB per rendition | run 2 |
| Database, 111,375 assets | 2–2.5 GB | 17–23 KB per asset |
| Encoded video | not extrapolable | no 4K source measured, see the baseline audit |

Run 3 processed more assets than the library of the baseline audit holds, because of the overlap; its rates are used here, its totals are not.

## Preliminary recommendation

Input for [#2148](https://github.com/isejalabs/homelab/issues/2148) and [#2149](https://github.com/isejalabs/homelab/issues/2149), to be confirmed by the outstanding tests.

- **Server:** keep a memory limit of at least 5 Gi for a bulk import. A `qa` worker of 6 GiB has about 5.3 GiB allocatable, so the server needs a larger node while importing.
- **Machine learning:** the place to add CPU for the bulk run, as a larger node or as remote machine learning. The memory limit of 3 Gi is ample (at most 1.3 GiB seen).
- **Database volume:** the 10 Gi of the cluster manifest are enough.
- **Queues during the initial import:** hold back Valkey updates and node maintenance while it runs, and start the missing jobs after any recreation of the Valkey pod. Whether `prod` should persist the queues is a question for [#2149](https://github.com/isejalabs/homelab/issues/2149).
- **Library paths:** make sure the import paths of the external libraries do not overlap before the `prod` import.
- **Cache dataset:** about 60 GB for the library images and the 19,264 renditions, plus the transcodes, which dominate and depend on the transcode policy.
- **Import strategy:** exclude RAW files before the first scan if the renditions are what the library should show; the RAW files alone would take almost twice as long as all other images together (about 64 h against 35 h) and cause most of the disk writes.

## Outstanding

- The rest of run 3: the jobs that were not queued again.
- Transcoding of the 4K videos.
- Higher job concurrency and CPU for machine learning, and remote machine learning for comparison.
- Resource use at idle with the full set, and the removal of the test data from `qa`.
