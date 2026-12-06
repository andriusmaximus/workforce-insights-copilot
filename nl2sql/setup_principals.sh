#!/usr/bin/env bash
# One-time setup of the per-role identities the NL2SQL executor impersonates (replaces setup_reader_sa.sh).
# Review before running. Creates service accounts only; NO key files and NO dataset-level grants.
#   nl2sql-exec, nl2sql-analyst           one per role
#   nl2sql-vm-<vendor>                    one per vendor_manager scope in --vendors (default V001,V002)
#   nl2sql-audit-writer                   may only write the audit table (dataEditor on that table)
# Each reader gets roles/bigquery.jobUser (run query jobs). What each may READ is set by
# `python -m semantic.enforce --apply` from semantic/policies.yaml (table-level grants, policy tags, row
# policies), never here, so the YAML stays the single source of truth.
# You get serviceAccountTokenCreator on each, so the trust boundary is the app process (your ADC), not IAM.
# Undo: gcloud iam service-accounts delete <sa>.   Old shared `nl2sql-reader`: see the note printed at the end.
set -euo pipefail
PROJECT="${GCP_PROJECT:?set GCP_PROJECT}"
ME="${NL2SQL_ME:-$(gcloud config get-value account)}"
VENDORS="${1:-${WF_SCOPE_VENDORS:-V001,V002}}"
OPS="${BQ_DATASET_PREFIX-wf_}ops"

mk() {  # name display
  gcloud iam service-accounts create "$1" --project "$PROJECT" --display-name "$2" 2>/dev/null \
    || echo "($1 already exists)"
  local sa="$1@${PROJECT}.iam.gserviceaccount.com"
  gcloud iam service-accounts add-iam-policy-binding "$sa" --project "$PROJECT" \
    --member "user:$ME" --role roles/iam.serviceAccountTokenCreator >/dev/null
  echo "$sa"
}

echo "Will create: nl2sql-exec nl2sql-analyst nl2sql-audit-writer and nl2sql-vm-<v> for: $VENDORS"
read -r -p "Continue? [y/N] " ok; [[ "$ok" == "y" ]] || exit 1

for r in exec analyst; do
  sa=$(mk "nl2sql-$r" "NL2SQL $r reader")
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$sa" \
    --role roles/bigquery.jobUser --condition=None >/dev/null
done
for v in ${VENDORS//,/ }; do
  [[ "$v" =~ ^V[0-9]{3}$ ]] || { echo "bad vendor id $v"; exit 1; }
  sa=$(mk "nl2sql-vm-$(echo "$v" | tr 'A-Z' 'a-z')" "NL2SQL vendor_manager $v")
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$sa" \
    --role roles/bigquery.jobUser --condition=None >/dev/null
done
AUD=$(mk nl2sql-audit-writer "NL2SQL audit writer")
# table-level: needs the audit table to exist (python -m pipeline.run_local --init)
bq query --project_id "$PROJECT" --use_legacy_sql=false \
  "GRANT \`roles/bigquery.dataEditor\` ON TABLE \`${PROJECT}.${OPS}.nl2sql_audit\` TO \"serviceAccount:${AUD}\""

cat <<MSG

Done. IAM can take a few minutes to propagate. Next:
  export WF_ADMIN_PRINCIPALS="user:$ME"          # keeps full access (pipeline, DQ, publish)
  export WF_SCOPE_VENDORS=$VENDORS
  python -m semantic.enforce --apply             # tags, row policies, table grants; then --check
  export NL2SQL_PER_ROLE_IDENTITIES=1 NL2SQL_REQUIRE_AUDIT=1
  python -m nl2sql "..." --role vendor_manager --scope V001 --audit-bq

Old shared reader: if you ran setup_reader_sa.sh, remove its dataset-level READER on wf_curated (it would
let that identity read every table) and delete the account when nothing uses it:
  gcloud iam service-accounts delete nl2sql-reader@${PROJECT}.iam.gserviceaccount.com
MSG
