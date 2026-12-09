// Chat UI. Every string from the server is untrusted and is only ever set with textContent;
// there is no innerHTML anywhere in this file. Chart specs are built and checked server-side.
(function () {
  "use strict";
  const log = document.getElementById("log");
  const form = document.getElementById("form");
  const input = document.getElementById("q");
  const send = document.getElementById("send");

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

  function table(columns, types, rows) {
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

  function details(label, build) {
    const d = el("details");
    d.appendChild(el("summary", "", label));
    build(d);
    return d;
  }

  function botMessage(body) {
    const card = el("div", "bot" + (body.status === "ok" || body.status === "refused" ? "" : " error"));
    if (body.answer_text) card.appendChild(el("div", "", body.answer_text));
    if (body.status !== "ok") return card;

    const chart = body.chart;
    if (chart && chart.type === "kpi") {
      const k = el("div", "kpi", fmt(body.rows[0][0]));
      k.appendChild(el("small", "", body.columns[0].replace(/_/g, " ")));
      card.appendChild(k);
    } else if (chart && chart.vega_lite) {
      renderChart(card, chart);
    }
    if (chart && chart.note) card.appendChild(el("p", "note", chart.note));
    (body.assumptions || []).forEach((a) => card.appendChild(el("p", "note", "Assumption: " + a)));

    if (body.rows.length) {
      const tbl = table(body.columns, body.column_types, body.rows);
      if (chart && chart.type === "table") {
        card.appendChild(tbl);
      } else {
        tbl.hidden = true;
        const btn = el("button", "link", "View table");
        btn.type = "button";
        btn.addEventListener("click", () => { tbl.hidden = !tbl.hidden; btn.textContent = tbl.hidden ? "View table" : "Hide table"; });
        card.appendChild(btn);
        card.appendChild(tbl);
      }
    }
    if (body.sql) card.appendChild(details("SQL", (d) => d.appendChild(el("pre", "", body.sql))));
    if ((body.metrics_used || []).length) {
      card.appendChild(details("Metric definitions", (d) => body.metrics_used.forEach((m) => {
        d.appendChild(el("pre", "", m.name + " [" + m.unit + "]\n" + m.description + "\nformula: " + m.formula + "\nwindow: " + m.default_window));
      })));
    }
    return card;
  }

  async function ask(q) {
    const u = el("div", "msg");
    u.appendChild(el("span", "user", q));
    log.appendChild(u);
    const m = el("div", "msg");
    const pending = el("div", "bot", "Thinking...");
    m.appendChild(pending);
    log.appendChild(m);
    log.scrollTop = log.scrollHeight;
    send.disabled = true;
    try {
      const r = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q }) });
      if (!r.ok) throw new Error("HTTP " + r.status);
      pending.replaceWith(botMessage(await r.json()));
    } catch (e) {
      pending.replaceWith(el("div", "bot error", "Request failed: " + e.message));
    } finally {
      send.disabled = false;
      log.scrollTop = log.scrollHeight;
    }
  }

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    input.value = "";
    ask(q);
  });

  fetch("/api/info").then((r) => r.json()).then((info) => {
    document.getElementById("ident").textContent = "role: " + info.role + (info.scope ? " / " + info.scope : "");
    if (info.mode === "replay") document.getElementById("banner").hidden = false;
    if (info.examples && info.examples.length) {
      const box = document.getElementById("examples");
      box.hidden = false;
      info.examples.slice(0, 12).forEach((q) => {
        const b = el("button", "", q);
        b.type = "button";
        b.addEventListener("click", () => ask(q));
        box.appendChild(b);
      });
    }
  });
})();
