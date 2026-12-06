#!/usr/bin/env bash
# One-time setup of the read-only identity the NL2SQL executor impersonates.
# Review before running. Creates ONE service account; no key files are created.
#   - roles/bigquery.jobUser          on the project   (needed to run query jobs)
#   - READER (dataViewer) access      on dataset wf_curated ONLY (not raw / staging / ops)
#   - roles/iam.serviceAccountTokenCreator on THAT service account for your user (impersonation)
# Undo: gcloud iam service-accounts delete "$SA"   (and remove the dataset access entry).
set -euo pipefail
PROJECT="${GCP_PROJECT:?set GCP_PROJECT}"
ME="${NL2SQL_ME:-$(gcloud config get-value account)}"
SA_NAME="nl2sql-reader"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
CURATED="${BQ_DATASET_PREFIX-wf_}curated"
PY="${PYTHON:-.venv/bin/python}"

gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT" \
  --display-name "NL2SQL read-only query runner" || echo "(service account already exists)"

gcloud projects add-iam-policy-binding "$PROJECT" \
  --member "serviceAccount:$SA" --role roles/bigquery.jobUser --condition=None >/dev/null

gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$PROJECT" \
  --member "user:$ME" --role roles/iam.serviceAccountTokenCreator >/dev/null

"$PY" - "$PROJECT" "$CURATED" "$SA" <<'PYEOF'
import sys
from google.cloud import bigquery
project, dataset, sa = sys.argv[1:4]
c = bigquery.Client(project=project)
ds = c.get_dataset(f"{project}.{dataset}")
entry = bigquery.AccessEntry("READER", "userByEmail", sa)
if entry not in ds.access_entries:
    ds.access_entries = [*ds.access_entries, entry]
    c.update_dataset(ds, ["access_entries"])
print(f"granted READER on {dataset} to {sa}")
PYEOF

echo
echo "Done. IAM can take a minute to propagate. Then:"
echo "  export NL2SQL_IMPERSONATE_SA=$SA"
echo "  python -m nl2sql.verify_reader"
