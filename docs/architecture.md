# Architecture

All data is synthetic.

![Architecture diagram](diagrams/architecture.png)

Vector version: [`diagrams/architecture.svg`](diagrams/architecture.svg). Regenerate with
`python docs/diagrams/architecture.py` (needs Graphviz `dot` and `pip install -r requirements-docs.txt`).

Legend: green = pipeline data flow, blue = question and answer path (the vertical blue arrow is the agent's
read-only query of `wf_curated` through the per-role or per-vendor service account), red = audit row written
before execute, grey dashed = semantic layer feeding retrieval, orange dotted = security/eval test traffic.
The semantic layer also feeds guardrails, `publish`, `enforce` and the dashboards. The E_* repair loop (capped)
runs between the guardrails and the LLM. Dashboards (`/dashboards`) go through the same agent path.

Key points

- The semantic layer is the single source of truth: agent, dashboards and validators all read it.
- Guardrails are defence in depth. Real enforcement is at the data layer (row access policies, policy tags,
  per-role read-only service accounts), applied by `semantic.enforce`.
- Role and vendor scope are fixed per process and never come from user text.
- Only generated SQL leaves the machine for BigQuery; LLM and embeddings run locally.
