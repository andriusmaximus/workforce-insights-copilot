"""Architecture diagram for docs/architecture/README.md.

Render: python docs/architecture/architecture.py   (needs graphviz `dot` + requirements-docs.txt)
Writes architecture.png and architecture.svg next to this file.

Layout: data pipeline on top (data first), query path below, one short link where the agent reads curated data.
No edge labels: steps are numbered in node labels and edge colours are explained in docs/architecture/README.md.
"""
from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.gcp.analytics import BigQuery
from diagrams.generic.storage import Storage
from diagrams.onprem.client import Client
from diagrams.onprem.workflow import Airflow
from diagrams.programming.flowchart import Document
from diagrams.programming.framework import FastAPI
from diagrams.programming.language import Python

OUT = Path(__file__).parent
FONT = "Helvetica Neue"
BLUE, GREEN, GREY, ORANGE, RED = "#1a73e8", "#1e8e3e", "#80868b", "#e8710a", "#d93025"
ICON = {"width": "0.8", "height": "1.7", "imagescale": "true", "fixedsize": "true"}

GRAPH = {
    "fontname": FONT, "fontsize": "26", "fontcolor": "#202124", "bgcolor": "white", "pad": "0.6",
    "nodesep": "0.9", "ranksep": "1.1", "splines": "ortho", "newrank": "true", "labelloc": "t",
}
NODE = {"fontname": FONT, "fontsize": "13", "fontcolor": "#3c4043", "margin": "0"}


def box(bg):
    return {"fontname": FONT + " Bold", "fontsize": "15", "fontcolor": "#202124", "style": "rounded,filled",
            "bgcolor": bg, "pencolor": "#dadce0", "margin": "28", "labeljust": "l"}


def e(color, style="solid", **kw):
    return Edge(color=color, style=style, penwidth="1.8", arrowsize="0.8", **kw)


def n(cls, label):
    return cls(label, **ICON)


for fmt in ("png", "svg"):
    with Diagram("Workforce Insights Copilot", filename=str(OUT / "architecture"), outformat=fmt,
                 show=False, direction="TB", graph_attr=GRAPH, node_attr=NODE) as d:
        with Cluster("Data pipeline: Airflow DAG workforce_daily, BigQuery", graph_attr=box("#eef6ef")):
            gen = n(Python, "data_gen\nsynthetic Parquet")
            load = n(Airflow, "load raw\n+ dq_raw")
            raw = n(BigQuery, "wf_raw")
            stage = n(Airflow, "stage\n+ dq_staging")
            stg = n(BigQuery, "wf_staging")
            marts = n(Airflow, "marts + ml")
            cur = n(BigQuery, "wf_curated\nmarts, ml_*")
            govern = n(Airflow, "publish, enforce\n+ dq_curated")

        sem = n(Storage, "semantic/*.yaml\nsingle source of truth")

        with Cluster("App and agent (local)", graph_attr=box("#eef3fd")):
            ui = n(Client, "Browser\nHTML + Vega-Lite")
            app = n(FastAPI, "FastAPI app\nrole + scope fixed")
            ret = n(Python, "1  retrieval\nlocal embeddings")
            llm = n(Python, "2  local LLM\nOllama")
            gr = n(Python, "3  sqlglot guardrails\n+ dry run, repair loop")
            audit = n(Python, "4  audit row\nfail-closed")
            exe = n(Python, "5  execute\nread-only SA + chart")

        ops = n(BigQuery, "wf_ops\naudit, test results")
        tests = n(Document, "security/ + eval/\nattack and score")

        # data flow
        gen >> e(GREEN) >> load >> e(GREEN) >> raw >> e(GREEN) >> stage >> e(GREEN) >> stg \
            >> e(GREEN) >> marts >> e(GREEN) >> cur >> e(GREEN) >> govern

        # query flow
        ui >> e(BLUE, dir="both") >> app >> e(BLUE) >> ret >> e(BLUE) >> llm >> e(BLUE, dir="both") >> gr \
            >> e(BLUE) >> audit >> e(BLUE) >> exe
        cur >> e(BLUE, dir="back") >> exe                                        # execute reads curated
        audit >> e(RED) >> ops                                                   # audit before execute

        ret >> e(GREY, "dashed", dir="back") >> sem
        app >> e(ORANGE, "dotted", dir="back") >> tests

        # horizontal rows: data pipeline on top, app and agent below
        for row in ([gen, load, raw, stage, stg, marts, cur, govern], [ui, app, ret, llm, gr, audit, exe]):
            d.dot.body.append("{rank=same; " + "; ".join(f'"{x._id}"' for x in row) + "}")

# The renderer links icons by absolute path into site-packages; inline them so the SVG is portable and
# carries no local paths.
import base64, re
_svg = OUT / "architecture.svg"
_svg.write_text(re.sub(r'xlink:href="(/[^"]+\.png)"',
                       lambda m: 'xlink:href="data:image/png;base64,' + base64.b64encode(Path(m.group(1)).read_bytes()).decode() + '"',
                       _svg.read_text()))
