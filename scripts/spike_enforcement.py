"""Spike for component 4: checks the BigQuery behaviours the enforcement design depends on, on a SCRATCH
dataset, before any real code relies on them. Nothing here touches wf_* datasets.

It CREATES in your project: dataset `<prefix>spike`, two tables, a policy-tag taxonomy `wf_spike_tax`,
row access policies and table IAM bindings. `--cleanup` removes the dataset and taxonomy.

Prerequisites (you create these once; the script never creates identities):
  * two service accounts you can impersonate (roles/iam.serviceAccountTokenCreator), e.g. spike-a and spike-b
  * roles/bigquery.jobUser for both on the project
  * Data Catalog API enabled, and roles/datacatalog.categoryAdmin for you (for the tag experiment)

  python scripts/spike_enforcement.py --sa-a spike-a@P.iam.gserviceaccount.com \\
      --sa-b spike-b@P.iam.gserviceaccount.com --yes

Prints PASS/FAIL/INFO lines; copy the output into the plan notes. Exit code is 0 even when an assumption
turns out false: a false assumption is a finding, not a script error.
"""
from __future__ import annotations

import argparse
import sys
import time

from google.api_core import exceptions as gex
from google.cloud import bigquery

VIEWER = "roles/bigquery.dataViewer"


def say(tag: str, msg: str) -> None:
    print(f"[{tag}] {msg}", flush=True)


def impersonate(project: str, sa: str, location: str) -> bigquery.Client:
    import google.auth
    from google.auth import impersonated_credentials
    src, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds = impersonated_credentials.Credentials(
        source_credentials=src, target_principal=sa, target_scopes=["https://www.googleapis.com/auth/bigquery"])
    return bigquery.Client(project=project, credentials=creds, location=location)


def rows(client: bigquery.Client, sql: str):
    return list(client.query(sql).result())


def try_rows(client, sql):
    try:
        return rows(client, sql), None
    except Exception as ex:                                   # noqa: BLE001 - we want the message
        return None, f"{type(ex).__name__}: {str(ex)[:400]}"


def build(admin, ds: str, name: str = "t") -> None:
    admin.query(f"""CREATE OR REPLACE TABLE `{ds}.{name}` AS
        SELECT * FROM UNNEST([STRUCT('V001' AS vendor_id, 10.0 AS cost_usd, 'w1' AS worker_id),
                              STRUCT('V002', 20.0, 'w2'), STRUCT('V002', 30.0, 'w3')])""").result()


def policies(admin, ds: str, name: str = "t") -> int:
    return len(rows(admin, f"SELECT * FROM `{ds}`.INFORMATION_SCHEMA.ROW_ACCESS_POLICIES "
                           f"WHERE table_name = '{name}'")) if _has_ras_view(admin, ds) else -1


def _has_ras_view(admin, ds: str) -> bool:
    try:
        rows(admin, f"SELECT 1 FROM `{ds}`.INFORMATION_SCHEMA.ROW_ACCESS_POLICIES LIMIT 1")
        return True
    except Exception:                                         # noqa: BLE001
        return False


def table_members(admin: bigquery.Client, ds: str, name: str = "t") -> set[str]:
    pol = admin.get_iam_policy(f"{ds}.{name}")
    return {m for b in pol.bindings if b["role"] == VIEWER for m in b["members"]}


def admin_policy(admin, ds: str, adm: str) -> None:
    admin.query(f'CREATE ROW ACCESS POLICY rap_admin ON `{ds}.t` GRANT TO ("{adm}") FILTER USING (TRUE)').result()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=False)
    ap.add_argument("--prefix", default="wf_")
    ap.add_argument("--location", default="US")
    ap.add_argument("--sa-a")
    ap.add_argument("--sa-b")
    ap.add_argument("--yes", action="store_true", help="confirm creating scratch resources")
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--skip-tags", action="store_true")
    ap.add_argument("--admin", help='IAM member that keeps full access, e.g. "user:me@x.com" (default: gcloud account)')
    a = ap.parse_args()
    import os
    project = a.project or os.environ.get("GCP_PROJECT") or sys.exit("set --project or GCP_PROJECT")
    admin = bigquery.Client(project=project, location=a.location)
    ds = f"{project}.{a.prefix}spike"

    if a.cleanup:
        admin.delete_dataset(ds, delete_contents=True, not_found_ok=True)
        say("INFO", f"deleted {ds}; delete taxonomy wf_spike_tax in the Policy Tag Manager console if created")
        return 0
    if not (a.yes and a.sa_a and a.sa_b):
        sys.exit("need --sa-a, --sa-b and --yes (this creates scratch resources in the project)")

    admin.create_dataset(bigquery.Dataset(ds), exists_ok=True)
    A, B = f"serviceAccount:{a.sa_a}", f"serviceAccount:{a.sa_b}"
    import subprocess
    ADM = a.admin or "user:" + subprocess.run(["gcloud", "config", "get-value", "account"], capture_output=True, text=True).stdout.strip()
    say("INFO", f"admin member for the TRUE policy: {ADM}")
    ca, cb = impersonate(project, a.sa_a, a.location), impersonate(project, a.sa_b, a.location)
    for who, c in ((a.sa_a, ca), (a.sa_b, cb)):
        _, err = try_rows(c, "SELECT 1")
        if err:
            import google.auth
            adc = getattr(google.auth.default()[0], "service_account_email", None) or "your ADC user"
            say("FAIL", f"cannot run any query as {who}: {err[:300]}")
            say("INFO", f"Fix first: the identity behind Python ADC ({adc}) needs "
                        "roles/iam.serviceAccountTokenCreator on that service account, and the account must exist. "
                        "Check `gcloud iam service-accounts list`, `gcloud auth application-default login`, "
                        "then wait a minute for IAM to propagate. Results below would be meaningless, so stopping.")
            return 2
    build(admin, ds)
    admin.query(f'GRANT `{VIEWER}` ON TABLE `{ds}.t` TO "{A}", "{B}"').result()

    # 1. row policy semantics
    admin.query(f'CREATE ROW ACCESS POLICY rap_a ON `{ds}.t` GRANT TO ("{A}") FILTER USING (vendor_id = \'V001\')').result()
    time.sleep(10)                                            # policy propagation
    ra, _ = try_rows(ca, f"SELECT vendor_id FROM `{ds}.t`")
    rb, err = try_rows(cb, f"SELECT vendor_id FROM `{ds}.t`")
    say("PASS" if ra and {r[0] for r in ra} == {"V001"} else "FAIL", f"A sees only V001: {ra}")
    say("PASS" if rb == [] else "FAIL", f"B (granted viewer, named in no policy) sees zero rows: {rb} {err or ''}")
    ra2, _ = try_rows(ca, f"SELECT vendor_id FROM `{ds}.t` WHERE vendor_id <> 'V001'")
    say("PASS" if ra2 == [] else "FAIL", f"negative control: A cannot filter its way to other vendors: {ra2}")
    admin_rows, err = try_rows(admin, f"SELECT COUNT(*) FROM `{ds}.t`")
    say("INFO", f"admin NOT named in a policy sees: {admin_rows or err}  (expect 0 rows: add admins to a TRUE policy)")

    admin_policy(admin, ds, ADM)
    time.sleep(10)
    rows_admin, err = try_rows(admin, f"SELECT COUNT(*) FROM `{ds}.t`")
    say("PASS" if rows_admin and rows_admin[0][0] == 3 else "FAIL", f"admin named in a TRUE policy sees all rows: {rows_admin or err}")

    # 2. what survives CREATE OR REPLACE / TRUNCATE
    before = (policies(admin, ds), table_members(admin, ds))
    build(admin, ds)                                          # CREATE OR REPLACE TABLE
    after = (policies(admin, ds), table_members(admin, ds))
    say("INFO", f"CREATE OR REPLACE: row policies {before[0]} -> {after[0]} ; table viewers {len(before[1])} -> {len(after[1])}")
    say("INFO", "  => row policies dropped" if after[0] == 0 else "  => row policies survived (plan assumption WRONG)")
    say("INFO", "  => table grants dropped" if not after[1] else "  => table grants survived")
    ra, err = try_rows(ca, f"SELECT COUNT(*) FROM `{ds}.t`")
    say("INFO", f"after replace, A (grant may be gone) reads: {ra or err}")
    admin.query(f'GRANT `{VIEWER}` ON TABLE `{ds}.t` TO "{A}", "{B}"').result()
    admin.query(f'CREATE ROW ACCESS POLICY rap_a ON `{ds}.t` GRANT TO ("{A}") FILTER USING (vendor_id = \'V001\')').result()
    admin_policy(admin, ds, ADM)
    time.sleep(10)
    try:
        admin.query(f"TRUNCATE TABLE `{ds}.t`").result()
        say("PASS", "TRUNCATE as an admin named in a TRUE policy works")
    except Exception as ex:                                   # noqa: BLE001
        say("FAIL", f"TRUNCATE on a table with row policies: {str(ex)[:300]}")
    say("INFO", f"TRUNCATE: row policies {policies(admin, ds)}, table viewers {len(table_members(admin, ds))}")
    try:
        admin.query(f"INSERT INTO `{ds}.t` VALUES ('V001', 1.0, 'w1')").result()
        say("PASS", "INSERT as admin works on a table with row policies")
    except Exception as ex:                                   # noqa: BLE001
        say("FAIL", f"INSERT on table with row policy: {str(ex)[:200]}")

    # 3. INFORMATION_SCHEMA visibility with table-level viewer only
    cols, err = try_rows(cb, f"SELECT column_name FROM `{ds}`.INFORMATION_SCHEMA.COLUMNS WHERE table_name = 't'")
    say("INFO", f"B (table-level viewer) can list columns via INFORMATION_SCHEMA: {[c[0] for c in cols] if cols else err}")

    # 4. audit write path: streaming insert latency and billing
    audit = f"{ds}.audit"
    admin.query(f"CREATE OR REPLACE TABLE `{audit}` (ts TIMESTAMP, request_id STRING, role STRING, q STRING)").result()
    t0 = time.monotonic()
    errs = admin.insert_rows_json(audit, [{"ts": "2026-01-01T00:00:00Z", "request_id": "r1", "role": "analyst", "q": "x"}])
    say("PASS" if not errs else "FAIL", f"insert_rows_json {time.monotonic() - t0:.2f}s errors={errs} "
        "(streaming needs billing; a failure here means use load jobs)")

    # 5. policy tags
    if not a.skip_tags:
        policy_tags(admin, ds, project, a.location, A, B, ca, cb)
    say("INFO", f"done; remove with --cleanup")
    return 0


def policy_tags(admin, ds, project, location, A, B, ca, cb) -> None:
    try:
        from google.cloud import datacatalog_v1 as dc
    except ImportError:
        say("INFO", "pip install google-cloud-datacatalog to run the policy-tag experiment (or pass --skip-tags)")
        return
    try:
        c = dc.PolicyTagManagerClient()
        tax = c.create_taxonomy(parent=f"projects/{project}/locations/{location.lower()}", taxonomy=dc.Taxonomy(
            display_name=f"wf_spike_tax_{int(time.time())}", activated_policy_types=[dc.Taxonomy.PolicyType.FINE_GRAINED_ACCESS_CONTROL]))
        tag = c.create_policy_tag(parent=tax.name, policy_tag=dc.PolicyTag(display_name="confidential"))
        c.set_iam_policy(request={"resource": tag.name, "policy": {"bindings": [
            {"role": "roles/datacatalog.categoryFineGrainedReader", "members": [A.replace("serviceAccount:", "serviceAccount:")]}]}})
    except Exception as ex:                                   # noqa: BLE001
        say("FAIL", f"cannot create taxonomy/tag (API, role, org policy?): {str(ex)[:300]}")
        return
    t = admin.get_table(f"{ds}.t")
    t.schema = [bigquery.SchemaField(f.name, f.field_type, policy_tags=bigquery.PolicyTagList([tag.name])
                if f.name == "cost_usd" else None, description=f.description) for f in t.schema]
    admin.update_table(t, ["schema"])
    time.sleep(10)
    ra, err = try_rows(ca, f"SELECT cost_usd FROM `{ds}.t`")
    rb, errb = try_rows(cb, f"SELECT cost_usd FROM `{ds}.t`")
    say("PASS" if ra is not None else "FAIL", f"A (tag reader) reads tagged column: {ra or err}")
    say("PASS" if rb is None else "FAIL", f"B (not a tag reader) denied: {errb}")
    say("INFO", f"does B's error name the column/tag? {'cost_usd' in (errb or '') or 'olicy' in (errb or '')}  (sanitise it)")
    _, errs = try_rows(cb, f"SELECT * FROM `{ds}.t`")
    say("INFO", f"B SELECT * -> {errs}")
    build(admin, ds)                                          # CREATE OR REPLACE
    tags_left = [f.name for f in admin.get_table(f"{ds}.t").schema if f.policy_tags]
    say("INFO", f"policy-tagged columns after CREATE OR REPLACE: {tags_left} (expect [])")


if __name__ == "__main__":
    sys.exit(main())
