# Step 1: data pipeline (Airflow in local containers via Podman)

All data is synthetic. Layers (BigQuery datasets, prefix `wf_` by default):

| Dataset | Content | Built by |
|---|---|---|
| `wf_raw` | files as delivered + `_load_date/_source_file/_loaded_at`; facts partitioned by `_load_date` | Parquet -> BigQuery load jobs (free) |
| `wf_staging` | typed, trimmed, de-duplicated, `is_complete` flag; facts partitioned by month, clustered | Pandas, then atomic upsert in SQL |
| `wf_curated` | `fct_timesheet` + 5 marts (window functions, partitioned/clustered) | BigQuery SQL (`sql/marts/`) |
| `wf_ops` | `load_audit` (rows per step), `dq_results` (every check, every run) | pipeline |

## One-time setup (Podman, no Docker Desktop)
`brew install astro` also installs Podman (Astro CLI 1.32+), so there is no Docker licence involved.
Tested on macOS (Apple silicon) with Astro CLI 1.48, Podman 6.2, Astro Runtime 3.3 (Airflow 3.3).
```bash
brew install astro                                         # also installs podman + krunkit
podman machine init                                        # one-time VM
podman machine set --memory 4096                           # default 2 GB is too small for Airflow
podman machine start                                       # needed again after every reboot
cd airflow && astro config set container.binary podman     # already committed in .astro/config.yaml
gcloud auth application-default login                      # creates the ADC file the containers use
cd .. && python data_gen/generate.py --split-daily         # writes data/raw/*_daily/ files
cp airflow/.env.example airflow/.env                       # then set GCP_PROJECT
```

## Run
```bash
cd airflow && astro dev start                              # UI: http://airflow.localhost:6563 (Airflow 3.3; no login prompt locally)
astro dev stop                                             # stop; `astro dev kill` also removes volumes
```
## Triggering the DAG
`workforce_daily` has **no schedule** (`schedule=None`) by design: the synthetic feed is finite
(files for 2024-01-01 .. 2026-01-22), so a calendar-driven schedule would run on empty days forever.
You trigger it by hand (UI: open the DAG, press the trigger button; or CLI), for any logical date.

| Goal | Config | Logical date |
|---|---|---|
| First load / rebuild everything | `{"full_history": true}` | any; today is fine, or 2026-01-22 to avoid the stale-feed warning |
| Replay one day | `{"full_history": false}` | a feed day, e.g. 2024-03-12 (files exist 2024-01-01 .. 2026-01-22) |

```bash
cd airflow && astro dev run dags trigger workforce_daily --conf '{"full_history": true}'
```
- A single-day run only touches that day's raw/staging rows but still rebuilds all marts from the
  whole staging layer. Days without a file (timesheets only arrive Tue-Thu; nothing after 2026-01-22)
  load 0 rows and raise a `warn`, not an error. Run `full_history` first so the marts have data.
- Runs are idempotent: re-running a day or the full history replaces rows and never duplicates them.
- Use one `full_history` run instead of ~700 single-day runs: BigQuery caps load jobs and table
  operations at ~1,500 per table per day.
- Without any container engine: `GCP_PROJECT=<id> python -m pipeline.run_local --date 2025-12-31 --full-history`
- Expected result of a full run: ~365k raw / ~364.9k staged timesheets, 120k task logs, and 6 curated
  tables; `wf_ops.dq_results` shows 0 errors and a few warnings (see below).

## Podman troubleshooting
- `Cannot connect to Podman` -> `podman machine start`.
- Build fails on `COPY packages.txt` -> the (empty) `airflow/packages.txt` must exist.
- Slow or OOM-killed tasks -> raise `podman machine set --memory` (stop the machine first).
- Bind mounts come from `~` (shared with the VM by default). The repo lives in OneDrive: keep
  `data/` and `sql/` "Always keep on this device" so the files are really on disk.

## Free-tier notes
- No GCS, no streaming inserts, no Composer/Dataproc/Dataflow: only batch load jobs and queries.
- Without a billing account (BigQuery sandbox) tables expire after 60 days by default.
- Data is ~13 MB; the whole pipeline is far below the 10 GB storage / 1 TB query monthly free limits.

## Data quality
`pipeline/dq.py` runs checks after raw, staging and curated. `error` checks fail the task and
block downstream steps; `warn` checks are recorded in `wf_ops.dq_results` only. Planted problems are
caught: duplicates (raw), null `hours_productive`, hours spikes (>60h/week) and empty days
(timesheets only arrive Tue-Thu). Expected warnings on a full run: raw duplicate timesheets,
null-rate of `hours_productive`, raw freshness ("days behind", because the feed ends in Jan 2026 and
you run it later), and the hours-out-of-range count. Results: `wf_ops.dq_results`.

## Tests
`python -m pytest -q` (project `.venv`): offline unit tests for cleaning, SQL/check rendering and the
DAG file. They do not touch BigQuery or Airflow; a successful full run is the end-to-end test.
