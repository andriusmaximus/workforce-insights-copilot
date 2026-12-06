"""Data-layer enforcement planner: turns `policies.yaml` + `entities.yaml` into the BigQuery state that
makes the roles real (policy tags, row access policies, table grants). Pure Python, no GCP imports, so
the plan is unit-testable offline. Applying and drift-checking it against a live project is a separate
step (see the build order in the component 4 plan) and needs the spike results first.

Why it exists: guardrails in `nl2sql/guardrails.py` are defence in depth. If one is bypassed, BigQuery
itself must still refuse. That only works if each role runs as its own principal and the principal's
access is set here from the same YAML the guardrails read.

Facts the plan relies on (verify in the spike before trusting a live apply):
  * a row access policy hides every row from principals it does not name, so admins/pipeline are named;
  * CREATE OR REPLACE TABLE drops row policies and policy tags, so the plan is re-applied after marts;
  * access is granted per table, never per dataset, so a freshly replaced table is unreadable to the
    reader principals until the plan is applied (fail-closed).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field

from semantic.model import SemanticModel, expand_tokens, sens_rank

VIEWER_ROLE = "roles/bigquery.dataViewer"
TAG_READER_ROLE = "roles/datacatalog.categoryFineGrainedReader"
SA_DOMAIN = "iam.gserviceaccount.com"
PROJECT_GROUPS = ("projectReaders", "projectWriters")   # BigQuery's default dataset entries: any project Viewer/Editor
READER_PREFIX = "serviceAccount:nl2sql-"     # every principal this module manages; stale ones are pruned


@dataclass(frozen=True)
class RowPolicy:
    table: str                       # fully qualified, unquoted
    name: str
    grantees: tuple[str, ...]        # IAM members
    filter: str                      # SQL boolean expression


@dataclass
class EnforcementPlan:
    taxonomy: str
    tags: tuple[str, ...]
    column_tags: dict[tuple[str, str], str] = field(default_factory=dict)      # (table, column) -> tag
    tag_grants: set[tuple[str, str]] = field(default_factory=set)              # (tag, member)
    row_policies: list[RowPolicy] = field(default_factory=list)
    table_grants: set[tuple[str, str]] = field(default_factory=set)            # (table, member)
    admins: tuple[str, ...] = ()
    reader_members: tuple[str, ...] = ()       # every NL2SQL principal; must have no access outside the plan
    boundary_datasets: tuple[str, ...] = ()    # datasets reader principals must not touch (PII boundary)
    acl_datasets: tuple[str, ...] = ()         # datasets that must carry no project-wide or nl2sql dataset-level grant
    vendors: tuple[str, ...] = ()              # row-scope ids that have an identity
    scope_source: tuple[str, str] | None = None   # (table, column) holding the scope ids in the data

    # ---- SQL (row policies and table grants are plain DDL/DCL) ----------------------------------
    def statements(self) -> list[str]:
        out: list[str] = []
        for p in sorted(self.row_policies, key=lambda r: (r.table, r.name)):
            members = ", ".join(f'"{m}"' for m in p.grantees)
            # CREATE OR REPLACE per policy: a table never passes through a state with no policies.
            out.append(f"CREATE OR REPLACE ROW ACCESS POLICY {p.name} ON `{p.table}` GRANT TO ({members}) "
                       f"FILTER USING ({p.filter});")
        for table, member in sorted(self.table_grants):
            out.append(f'GRANT `{VIEWER_ROLE}` ON TABLE `{table}` TO "{member}";')
        return out

    def principals_for(self, table: str) -> set[str]:
        return {m for t, m in self.table_grants if t == table}

    def describe(self) -> str:
        lines = [f"taxonomy {self.taxonomy}: tags {', '.join(self.tags)}"]
        lines += [f"  tag {tag} on {t.rsplit('.', 1)[-1]}.{c}" for (t, c), tag in sorted(self.column_tags.items())]
        lines += [f"  tag reader {tag}: {m}" for tag, m in sorted(self.tag_grants)]
        lines += ["  " + s for s in self.statements()]
        return "\n".join(lines)


def member(principal: str, project: str) -> str:
    return f"serviceAccount:{principal}@{project}.{SA_DOMAIN}"


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", s)


def _check_vendor(role, vendor: str) -> str:
    if not re.fullmatch(role.scope_pattern, vendor) or "'" in vendor:
        raise ValueError(f"scope id {vendor!r} does not match {role.scope_pattern!r}")
    return vendor


def plan(model: SemanticModel, cfg, vendors: list[str], admins: list[str]) -> EnforcementPlan:
    """`cfg` is a pipeline Config (project + dataset tokens). `vendors` are the row-scope ids to provision an
    identity for; `admins` are IAM members (e.g. "user:me@x.com") that keep full access."""
    if not admins:
        raise ValueError("at least one admin principal is required: row policies hide all rows from "
                         "principals they do not name, which would empty the pipeline's own reads")
    if model.taxonomy is None:
        raise ValueError("policies.yaml has no taxonomy")
    tokens, project = cfg.tokens(), cfg.project
    tables = {en: expand_tokens(e.table, tokens) for en, e in model.entities.items()}

    # identities: role -> [(principal id, scope or None)]
    identities: dict[str, list[tuple[str, str | None]]] = {}
    for rn, r in model.roles.items():
        if r.row_scope_dimension:
            identities[rn] = [(r.principal_for(_check_vendor(r, v)), v) for v in vendors]
        else:
            identities[rn] = [(r.principal_for(None), None)]
    members = {pid: member(pid, project) for ids in identities.values() for pid, _ in ids}

    p = EnforcementPlan(taxonomy=model.taxonomy.name, tags=model.taxonomy.tags, admins=tuple(admins),
                        reader_members=tuple(sorted(members.values())),
                        boundary_datasets=(cfg.raw, cfg.staging, cfg.ops),
                        acl_datasets=(cfg.curated, cfg.raw, cfg.staging, cfg.ops), vendors=tuple(vendors))

    # column policy tags: any column whose sensitivity has a tag
    for en, e in model.entities.items():
        for c in e.columns.values():
            if c.sensitivity in model.taxonomy.tags:
                p.column_tags[(tables[en], c.name)] = c.sensitivity

    # tag readers: roles whose ceiling reaches the tag, plus admins
    for tag in model.taxonomy.tags:
        for rn, r in model.roles.items():
            if sens_rank(r.max_sensitivity) >= sens_rank(tag):
                p.tag_grants |= {(tag, members[pid]) for pid, _ in identities[rn]}
        p.tag_grants |= {(tag, a) for a in admins}

    # table access (per table, never per dataset) mirrors entity_allowed / column_access
    for rn in model.roles:
        for en in model.entities:
            if model.column_access(rn, en):
                p.table_grants |= {(tables[en], members[pid]) for pid, _ in identities[rn]}

    # row policies on every table that carries a scope dimension
    scoped_dims = {r.row_scope_dimension for r in model.roles.values() if r.row_scope_dimension}
    for dim in sorted(scoped_dims):
        for en, col in model.dimensions[dim].columns.items():
            t = tables[en]
            wide = [members[pid] for rn, ids in identities.items() if not model.roles[rn].row_scope_dimension
                    and model.column_access(rn, en) for pid, _ in ids] + list(admins)
            base = _slug(t.rsplit(".", 1)[-1])
            p.row_policies.append(RowPolicy(t, f"rap_{base}_all", tuple(wide), "TRUE"))
            for rn, ids in identities.items():
                if model.roles[rn].row_scope_dimension != dim or not model.column_access(rn, en):
                    continue
                for pid, v in ids:
                    p.row_policies.append(RowPolicy(t, f"rap_{base}_{_slug(pid)}", (members[pid],),
                                                    f"{col} = '{v}'"))
    for dim in sorted(scoped_dims):
        for en, col in model.dimensions[dim].columns.items():
            if p.scope_source is None and en in tables:
                p.scope_source = (tables[en], col)
    return p


# --------------------------------------------------------------------------- live state
@dataclass
class LiveState:
    """What BigQuery actually has, in the same shape as the plan (so comparison is pure)."""
    tag_readers: dict[str, set[str]] = field(default_factory=dict)         # tag -> members; missing tag = absent
    column_tags: dict[tuple[str, str], str] = field(default_factory=dict)
    row_policies: dict[str, set[str]] = field(default_factory=dict)        # table -> policy names
    table_viewers: dict[str, set[str]] = field(default_factory=dict)       # table -> nl2sql reader members
    dataset_members: dict[str, set[str]] = field(default_factory=dict)     # dataset -> ACL entries (members / groups)
    data_vendors: set[str] = field(default_factory=set)                    # scope ids present in the data


def drift(plan: EnforcementPlan, live: LiveState) -> list[str]:
    """Differences between intent and reality. Empty list = enforcement matches policy."""
    out: list[str] = []
    for tag in plan.tags:
        want = {m for t, m in plan.tag_grants if t == tag}
        if tag not in live.tag_readers:
            out.append(f"policy tag {tag} missing")
        elif live.tag_readers[tag] != want:
            out.append(f"tag {tag} readers differ: extra={sorted(live.tag_readers[tag] - want)} "
                       f"missing={sorted(want - live.tag_readers[tag])}")
    for key, tag in plan.column_tags.items():
        if live.column_tags.get(key) != tag:
            out.append(f"{key[0].rsplit('.', 1)[-1]}.{key[1]} not tagged {tag}")
    for key in set(live.column_tags) - set(plan.column_tags):
        out.append(f"{key[0].rsplit('.', 1)[-1]}.{key[1]} carries an unplanned tag")
    tables = {t for t, _ in plan.table_grants} | {p.table for p in plan.row_policies}
    for t in sorted(tables):
        want_pol = {p.name for p in plan.row_policies if p.table == t}
        have_pol = live.row_policies.get(t, set())
        if want_pol - have_pol:
            out.append(f"{t.rsplit('.', 1)[-1]}: missing row policies {sorted(want_pol - have_pol)}")
        if have_pol - want_pol:
            out.append(f"{t.rsplit('.', 1)[-1]}: unplanned row policies {sorted(have_pol - want_pol)}")
        want_v, have_v = plan.principals_for(t), live.table_viewers.get(t, set())
        if want_v != have_v:
            out.append(f"{t.rsplit('.', 1)[-1]}: viewers differ extra={sorted(have_v - want_v)} "
                       f"missing={sorted(want_v - have_v)}")
    for ds in plan.acl_datasets:
        bad = {e for e in live.dataset_members.get(ds, set())
               if e in PROJECT_GROUPS or e.startswith(READER_PREFIX)}
        if bad:
            out.append(f"{ds} has dataset-level access that bypasses table grants: {sorted(bad)}")
    if live.data_vendors - set(plan.vendors):
        out.append(f"vendors in the data without an identity: {sorted(live.data_vendors - set(plan.vendors))}")
    return out


def _tag_index(cfg, plan: EnforcementPlan, create: bool):
    """display name -> resource name for the plan's tags (creating taxonomy/tags when `create`)."""
    from google.cloud import datacatalog_v1 as dc
    c = dc.PolicyTagManagerClient()
    parent = f"projects/{cfg.project}/locations/{cfg.location.lower()}"
    tax = next((t for t in c.list_taxonomies(parent=parent) if t.display_name == plan.taxonomy), None)
    if tax is None:
        if not create:
            return c, None, {}
        tax = c.create_taxonomy(parent=parent, taxonomy=dc.Taxonomy(
            display_name=plan.taxonomy, description="NL2SQL column sensitivity",
            activated_policy_types=[dc.Taxonomy.PolicyType.FINE_GRAINED_ACCESS_CONTROL]))
    tags = {t.display_name: t.name for t in c.list_policy_tags(parent=tax.name)}
    if create:
        for name in plan.tags:
            if name not in tags:
                tags[name] = c.create_policy_tag(parent=tax.name, policy_tag=dc.PolicyTag(display_name=name)).name
    return c, tax, tags


def read_state(cfg, plan: EnforcementPlan) -> LiveState:
    from google.api_core import exceptions as gex
    from pipeline import bq
    client = bq.client(cfg)
    st = LiveState()
    c, tax, tags = _tag_index(cfg, plan, create=False)
    by_res = {v: k for k, v in tags.items()}
    for tag, res in tags.items():
        pol = c.get_iam_policy(request={"resource": res})
        st.tag_readers[tag] = {m for b in pol.bindings if b.role == TAG_READER_ROLE for m in b.members}
    tables = sorted({t for t, _ in plan.table_grants} | {p.table for p in plan.row_policies} |
                    {t for t, _ in plan.column_tags})
    for t in tables:
        try:
            tbl = client.get_table(t)
        except gex.NotFound:
            continue
        for f in tbl.schema:
            for res in (f.policy_tags.names if f.policy_tags else []):
                st.column_tags[(t, f.name)] = by_res.get(res, res)
        st.table_viewers[t] = {m for b in client.get_iam_policy(t).bindings if b["role"] == VIEWER_ROLE
                               for m in b["members"] if m.startswith(READER_PREFIX)}
        ds, name = t.rsplit(".", 1)
        rows = list(client.query(f"SELECT * FROM `{ds}`.INFORMATION_SCHEMA.ROW_ACCESS_POLICIES "
                                 f"WHERE table_name = '{name}'").result())
        st.row_policies[t] = {str(next((v for k, v in r.items() if k.lower().endswith(("policy_name", "policy_id"))), ""))
                              for r in rows}
    for ds in plan.acl_datasets:
        try:
            ents = client.get_dataset(ds).access_entries
        except gex.NotFound:
            continue
        st.dataset_members[ds] = {_entry_member(e) for e in ents if e.entity_type in ("userByEmail", "specialGroup")}
    if plan.scope_source:
        t, col = plan.scope_source
        st.data_vendors = {str(r[0]) for r in client.query(f"SELECT DISTINCT {col} FROM `{t}`").result()}
    return st


def _entry_member(e) -> str:
    if e.entity_type == "specialGroup":
        return str(e.entity_id)
    email = str(e.entity_id)
    return ("serviceAccount:" if email.endswith("gserviceaccount.com") else "user:") + email


def data_vendors(cfg, model) -> list[str]:
    """Distinct row-scope ids present in the data (live). `--vendors all` and WF_SCOPE_VENDORS=all use this."""
    from pipeline import bq
    dim = next(r.row_scope_dimension for r in model.roles.values() if r.row_scope_dimension)
    en, col = next(iter(model.dimensions[dim].columns.items()))
    t = expand_tokens(model.entities[en].table, cfg.tokens())
    return sorted(str(r[0]) for r in bq.client(cfg).query(f"SELECT DISTINCT {col} FROM `{t}` ORDER BY 1").result())


def resolve_vendors(cfg, model, spec: str) -> list[str]:
    return data_vendors(cfg, model) if spec.strip().lower() == "all" else \
        [v.strip() for v in spec.split(",") if v.strip()]


def check(cfg, plan: EnforcementPlan) -> list[str]:
    return drift(plan, read_state(cfg, plan))


def apply(cfg, plan: EnforcementPlan) -> None:
    """Make BigQuery match the plan. Idempotent. Order matters for safety: tags and column tags first,
    then policies, then grants last, so a table is never readable before its restrictions exist."""
    from google.cloud import bigquery
    from pipeline import bq
    client = bq.client(cfg)
    c, _tax, tags = _tag_index(cfg, plan, create=True)
    for tag, res in tags.items():
        members = sorted({m for t, m in plan.tag_grants if t == tag})
        c.set_iam_policy(request={"resource": res, "policy": {"bindings": [
            {"role": TAG_READER_ROLE, "members": members}]}})
    by_table: dict[str, dict[str, str]] = {}
    for (t, col), tag in plan.column_tags.items():
        by_table.setdefault(t, {})[col] = tags[tag]
    for t, cols in by_table.items():
        tbl = client.get_table(t)
        tbl.schema = [bigquery.SchemaField(f.name, f.field_type, mode=f.mode, description=f.description,
                                           fields=f.fields,
                                           policy_tags=bigquery.PolicyTagList([cols[f.name]]) if f.name in cols
                                           else f.policy_tags) for f in tbl.schema]
        client.update_table(tbl, ["schema"])
    for stmt in plan.statements():
        if stmt.startswith("CREATE OR REPLACE ROW ACCESS POLICY"):
            client.query(stmt).result()
    for table, member in sorted(plan.table_grants):                    # grants last
        client.query(f'GRANT `{VIEWER_ROLE}` ON TABLE `{table}` TO "{member}";').result()
    for ds in plan.acl_datasets:                                       # no project-wide or nl2sql dataset grants
        d = client.get_dataset(ds)
        keep = [e for e in d.access_entries
                if not (e.entity_type == "specialGroup" and e.entity_id in PROJECT_GROUPS)
                and not (e.entity_type == "userByEmail" and _entry_member(e).startswith(READER_PREFIX))]
        if len(keep) != len(d.access_entries):
            d.access_entries = keep
            client.update_dataset(d, ["access_entries"])
    live = read_state(cfg, plan)                                       # prune what the plan no longer names
    for t, have in live.table_viewers.items():
        for m in sorted(have - plan.principals_for(t)):
            client.query(f'REVOKE `{VIEWER_ROLE}` ON TABLE `{t}` FROM "{m}";').result()
    for t, have in live.row_policies.items():
        for name in sorted(have - {p.name for p in plan.row_policies if p.table == t}):
            client.query(f"DROP ROW ACCESS POLICY IF EXISTS {name} ON `{t}`;").result()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="semantic.enforce",
                                 description="Print the enforcement plan; --check diffs it against BigQuery; "
                                             "--apply makes BigQuery match it.")
    ap.add_argument("--apply", action="store_true", help="apply the plan to BigQuery / Data Catalog")
    ap.add_argument("--check", action="store_true", help="exit 1 if live state differs from the plan")
    ap.add_argument("--vendors", default=os.environ.get("WF_SCOPE_VENDORS", "all"),
                    help='comma-separated row-scope ids, or "all" = every vendor in the data')
    ap.add_argument("--admins", default=os.environ.get("WF_ADMIN_PRINCIPALS", ""),
                    help='IAM members that keep full access, e.g. "user:me@x.com"')
    a = ap.parse_args(argv)
    from pipeline.config import load_config
    from semantic.loader import load
    admins = [x.strip() for x in a.admins.split(",") if x.strip()]
    cfg = load_config()
    model = load()
    pl = plan(model, cfg, resolve_vendors(cfg, model, a.vendors), admins)
    if not (a.apply or a.check):
        print(pl.describe())
        return 0
    if a.apply:
        apply(cfg, pl)
        print("applied")
    d = check(cfg, pl)
    print("\n".join(f"DRIFT {x}" for x in d) or "enforcement matches policy")
    return 1 if d else 0


if __name__ == "__main__":
    sys.exit(main())
