// Dashboards. Every string from the server is untrusted and is only ever set with textContent;
// there is no innerHTML in this file. Chart specs are built and checked server-side (nl2sql/charts.py).
(function () {
  "use strict";
  const board = document.getElementById("board");

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function fmt(v) {
    if (v === null || v === undefined) return "";
    if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(Math.round(v * 10000) / 10000);
    return String(v);
  }

  function table(columns, rows) {
    const t = el("table");
    const head = el("tr");
    columns.forEach((c) => head.appendChild(el("th", "", c)));
    t.appendChild(head);
    rows.forEach((r) => {
      const tr = el("tr");
      r.forEach((v) => tr.appendChild(el("td", typeof v === "number" ? "num" : "", fmt(v))));
      t.appendChild(tr);
    });
    const wrap = el("div", "scroll");
    wrap.appendChild(t);
    return wrap;
  }

  function renderChart(host, chart) {
    const box = el("div", "chart");
    host.appendChild(box);
    const dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    window.vegaEmbed(box, chart.vega_lite, {
      actions: false, renderer: "svg", ast: true, expr: window.vegaInterpreter, theme: dark ? "dark" : undefined,
    }).catch((e) => { box.replaceWith(el("p", "note", "The chart could not be drawn: " + e.message)); });
  }

  function fill(card, body) {
    card.querySelector(".loading").remove();
    if (body.status !== "ok") {
      card.classList.add("error");
      card.appendChild(el("p", "note", body.answer_text || "This tile could not be loaded."));
      return;
    }
    const chart = body.chart;
    if (!chart) {
      card.appendChild(el("p", "note", "No rows for this period."));
    } else if (chart.type === "kpi") {
      const k = el("div", "kpi", fmt(body.rows[0][0]));
      k.appendChild(el("small", "", body.columns[0].replace(/_/g, " ")));
      card.appendChild(k);
    } else if (chart.vega_lite) {
      renderChart(card, chart);
    } else {
      card.appendChild(table(body.columns, body.rows));
    }
    if (chart && chart.note) card.appendChild(el("p", "note", chart.note));
    const d = el("details");
    d.appendChild(el("summary", "", "SQL and definitions"));
    d.appendChild(el("pre", "", body.sql));
    (body.metrics_used || []).forEach((m) => {
      d.appendChild(el("pre", "", m.name + " [" + m.unit + "]\n" + m.description + "\nformula: " + m.formula + "\nwindow: " + m.default_window));
    });
    card.appendChild(d);
  }

  async function loadTile(dash, tile, card) {
    try {
      const r = await fetch("/api/dashboards/" + encodeURIComponent(dash.id) + "/" + encodeURIComponent(tile.id));
      if (!r.ok) throw new Error("HTTP " + r.status);
      fill(card, await r.json());
    } catch (e) {
      card.querySelector(".loading").remove();
      card.classList.add("error");
      card.appendChild(el("p", "note", "This tile could not be loaded."));
    }
  }

  async function init() {
    const info = await (await fetch("/api/info")).json();
    document.getElementById("ident").textContent = "role: " + info.role + (info.scope ? " / " + info.scope : "");
    const list = await (await fetch("/api/dashboards")).json();
    if (!list.available) {
      board.appendChild(el("p", "note", "Dashboards need live mode (they query the warehouse). Replay mode has no data behind them."));
      return;
    }
    list.dashboards.forEach((dash) => {
      const sec = el("section", "dashboard");
      sec.appendChild(el("h2", "", dash.title));
      const grid = el("div", "grid");
      sec.appendChild(grid);
      board.appendChild(sec);
      dash.tiles.forEach((tile) => {
        const card = el("div", "tile");
        card.appendChild(el("h3", "", tile.title));
        card.appendChild(el("p", "note loading", "Loading..."));
        grid.appendChild(card);
        loadTile(dash, tile, card);
      });
    });
  }
  init();
})();
