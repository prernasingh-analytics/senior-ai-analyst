/* Senior AI Analyst: renders the investigation trace and the structured answer (KPIs, text, charts, tables).
   Shared by the chat app (app/static/app.js) and the landing page replays (site/). Needs ECharts 5 (window.echarts). */
(function () {
  "use strict";
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const charts = new Set();

  /* ---------- tiny, safe markdown: **bold**, *italic*, `code`, [q3] citations, bullet lists, paragraphs */
  function md(text) {
    const inline = (s) => esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*(?!\s)(.+?)\*(?!\*)/g, "$1<em>$2</em>")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\[((?:[qc]\d+(?:,\s*)?)+)\]/g, (m, ids) => ids.split(/,\s*/).map((id) => `<button class="cite" data-ref="${id}" type="button">${id}</button>`).join(""));
    const out = []; let list = null;
    for (const line of String(text || "").split(/\n/)) {
      const m = line.match(/^\s*[-•*]\s+(.*)/);
      if (m) { if (!list) { list = []; } list.push(`<li>${inline(m[1])}</li>`); continue; }
      if (list) { out.push(`<ul>${list.join("")}</ul>`); list = null; }
      if (line.trim()) out.push(`<p>${inline(line)}</p>`);
    }
    if (list) out.push(`<ul>${list.join("")}</ul>`);
    return out.join("");
  }

  /* ---------- number formatting */
  function fmt(v, unit, digits) {
    if (v == null || v === "") return "–";
    if (typeof v !== "number") return esc(v);
    switch (unit) {
      case "pct": return (v * 100).toFixed(digits ?? 1) + "%";
      case "pp": return (v >= 0 ? "+" : "") + (v * 100).toFixed(digits ?? 2) + " pp";
      case "days": return v.toFixed(digits ?? 1) + " d";
      case "hours": return v.toFixed(digits ?? 1) + " h";
      case "score": return v.toFixed(digits ?? 2);
      case "brl": return "R$" + v.toLocaleString("en-US", { maximumFractionDigits: digits ?? 0 });
      case "km": return Math.round(v).toLocaleString("en-US") + " km";
      default:
        if (Number.isInteger(v)) return v.toLocaleString("en-US");
        return Math.abs(v) >= 100 ? v.toLocaleString("en-US", { maximumFractionDigits: 0 }) : v.toFixed(digits ?? (Math.abs(v) < 1 ? 3 : 2));
    }
  }
  function colUnit(name, res) {
    const n = name.toLowerCase(), u = res && res.unit;
    if (/_effect$/.test(n)) return u === "pct" ? "pp" : u;
    if (/^share_/.test(n) || /(_rate|_share)$/.test(n) || n === "late_rate") return "pct";
    if (/^rate_[ab]$/.test(n) || n === "value") return u || null;
    if (/_days$/.test(n)) return "days";
    if (/_km$/.test(n)) return "km";
    if (/review$/.test(n) || n === "avg_review") return "score";
    if (/^corr/.test(n)) return null;
    return null;
  }

  /* ---------- charts */
  function palette() {
    return { ink: css("--ink") || "#1b2330", muted: css("--muted") || "#667085", line: css("--line") || "#e4e7ec",
      series: [css("--c1") || "#2f6fde", css("--c2") || "#e0763c", css("--c3") || "#1a9e77", css("--c4") || "#8a5cd6"],
      hi: css("--hi") || "#d6453d", good: css("--good") || "#1a9e77", bad: css("--alert") || "#d6453d" };
  }
  function axisFmt(unit) { return (v) => unit === "pct" ? Math.round(v * 1000) / 10 + "%" : unit === "pp" ? Math.round(v * 1000) / 10 + "pp" : (Math.abs(v) >= 1000 ? (v / 1000) + "k" : v); }

  const GRID = { RR: [0, 2], AP: [0, 4], AM: [1, 1], PA: [1, 3], MA: [1, 4], CE: [1, 5], RN: [1, 6], AC: [2, 0], RO: [2, 1], MT: [2, 2], TO: [2, 3], PI: [2, 4], PE: [2, 5], PB: [2, 6],
    MS: [3, 2], GO: [3, 3], DF: [3, 4], BA: [3, 5], AL: [3, 6], PR: [4, 2], SP: [4, 3], MG: [4, 4], ES: [4, 5], SE: [4, 6], SC: [5, 2], RJ: [5, 4], RS: [6, 2] };

  function stateGrid(box, spec) {
    const vals = {}; spec.categories.forEach((s, i) => { vals[s] = spec.series[0].data[i]; });
    const nums = Object.values(vals).filter((v) => typeof v === "number");
    const lo = Math.min(...nums), hi = Math.max(...nums);
    const wrap = el("div", "sgrid");
    Object.entries(GRID).forEach(([st, [r, c]]) => {
      const v = vals[st], t = typeof v === "number" ? (v - lo) / ((hi - lo) || 1) : null;
      const tile = el("div", "stile" + (t == null ? " empty" : ""), `<b>${st}</b><span>${t == null ? "" : fmt(v, spec.unit)}</span>`);
      tile.style.gridRow = r + 1; tile.style.gridColumn = c + 1;
      if (t != null) { tile.style.setProperty("--t", t.toFixed(3)); tile.title = `${st}: ${fmt(v, spec.unit)}`; }
      wrap.appendChild(tile);
    });
    const legend = el("div", "slegend", `<span>${fmt(lo, spec.unit)}</span><i></i><span>${fmt(hi, spec.unit)}</span>`);
    box.append(wrap, legend);
  }

  function chart(box, spec) {
    box.innerHTML = "";
    const head = el("div", "chart-head", `<h4>${esc(spec.title)}</h4><span class="src">${esc(spec.chart_id)} · from ${esc(spec.source_query)}</span>`);
    box.appendChild(head);
    if (spec.type === "state_grid") { stateGrid(box, spec); return; }
    if (!window.echarts) { box.appendChild(el("p", "muted", "Chart library not loaded.")); return; }
    const area = el("div", "chart-area"); box.appendChild(area);
    const p = palette(), unit = spec.unit, hl = new Set(spec.highlight || []);
    const base = {
      textStyle: { fontFamily: "inherit", color: p.ink }, animationDuration: 500,
      grid: { left: 8, right: 28, top: 28, bottom: 8, containLabel: true },
      tooltip: { trigger: spec.type === "scatter" ? "item" : "axis", valueFormatter: (v) => fmt(v, unit), confine: true },
      legend: spec.series.length > 1 ? { top: 0, textStyle: { color: p.muted } } : undefined,
    };
    const cat = { type: "category", data: spec.categories, axisLine: { lineStyle: { color: p.line } }, axisLabel: { color: p.muted, hideOverlap: true }, axisTick: { show: false } };
    const val = { type: "value", splitLine: { lineStyle: { color: p.line } }, axisLabel: { color: p.muted, formatter: axisFmt(unit) } };
    let opt;
    if (spec.type === "waterfall") {
      const items = spec.categories.map((c, i) => [c, spec.series[0].data[i]]);
      const top = items.slice(0, 8), rest = items.slice(8).reduce((s, [, v]) => s + (v || 0), 0);
      if (items.length > 8) top.push(["all others", rest]);
      const start = spec.start ? spec.start.value : 0;
      const labels = [spec.start ? spec.start.label : "start", ...top.map((t) => t[0]), spec.end ? spec.end.label : "end"];
      const baseArr = [0], up = [start], down = [0]; let run = start;
      top.forEach(([, v]) => { v = v || 0; if (v >= 0) { baseArr.push(run); up.push(v); down.push(0); } else { baseArr.push(run + v); up.push(0); down.push(-v); } run += v; });
      baseArr.push(0); up.push(spec.end ? spec.end.value : run); down.push(0);
      const startUnit = unit === "pp" ? "pct" : unit;
      opt = { ...base, legend: undefined, xAxis: { ...cat, data: labels, axisLabel: { color: p.muted, interval: 0, rotate: labels.length > 6 ? 30 : 0 } }, yAxis: { ...val, axisLabel: { color: p.muted, formatter: axisFmt(startUnit) } },
        tooltip: { trigger: "axis", confine: true, formatter: (ps) => { const i = ps[0].dataIndex; if (i === 0 || i === labels.length - 1) return `${esc(labels[i])}: ${fmt(up[i], startUnit)}`; return `${esc(labels[i])}: ${fmt(up[i] - down[i], "pp")}`; } },
        series: [
          { type: "bar", stack: "w", data: baseArr, itemStyle: { color: "transparent" }, emphasis: { disabled: true } },
          { type: "bar", stack: "w", data: up.map((v, i) => ({ value: v, itemStyle: { color: i === 0 || i === labels.length - 1 ? p.series[0] : p.bad, borderRadius: 3 } })) },
          { type: "bar", stack: "w", data: down, itemStyle: { color: p.good, borderRadius: 3 } },
        ] };
    } else if (spec.type === "scatter") {
      const data = spec.categories.map((x, i) => ({ value: [x, spec.series[0].data[i]], name: spec.labels ? spec.labels[i] : "" }));
      opt = { ...base, xAxis: { type: "value", name: spec.x, nameLocation: "middle", nameGap: 26, scale: true, splitLine: { lineStyle: { color: p.line } }, axisLabel: { color: p.muted } },
        yAxis: val, tooltip: { trigger: "item", confine: true, formatter: (d) => `${esc(d.name)}<br>${esc(spec.x)}: ${fmt(d.value[0])}<br>${esc(spec.y[0])}: ${fmt(d.value[1], unit)}` },
        series: [{ type: "scatter", data, symbolSize: 11, itemStyle: { color: p.series[0], opacity: .85 }, label: { show: true, formatter: "{b}", position: "right", color: p.muted, fontSize: 10 } }] };
    } else if (spec.type === "heatmap") {
      const ys = spec.series.map((s) => s.name), data = [];
      spec.series.forEach((s, yi) => s.data.forEach((v, xi) => data.push([xi, yi, v])));
      const nums = data.map((d) => d[2]).filter((v) => typeof v === "number");
      opt = { ...base, xAxis: cat, yAxis: { type: "category", data: ys, axisLabel: { color: p.muted } }, tooltip: { position: "top", confine: true, valueFormatter: (v) => fmt(v, unit) },
        visualMap: { min: Math.min(...nums), max: Math.max(...nums), calculable: false, orient: "horizontal", left: "center", bottom: 0, inRange: { color: [css("--heat0") || "#eef4ff", p.series[0]] }, formatter: axisFmt(unit) },
        grid: { ...base.grid, bottom: 40 }, series: [{ type: "heatmap", data }] };
    } else {
      const isLine = spec.type === "line", stacked = spec.type === "stacked_bar";
      opt = { ...base, xAxis: { ...cat, boundaryGap: !isLine }, yAxis: val,
        series: spec.series.map((s, k) => ({
          name: s.name, type: isLine ? "line" : "bar", stack: stacked ? "s" : undefined, smooth: false, showSymbol: isLine && spec.categories.length < 30, symbolSize: 5,
          lineStyle: { width: 2.5 }, barMaxWidth: 38, color: p.series[k % p.series.length],
          data: s.data.map((v, i) => hl.has(String(spec.categories[i])) && spec.series.length === 1 && !isLine ? { value: v, itemStyle: { color: p.hi } } : v),
          itemStyle: { borderRadius: stacked ? 0 : [3, 3, 0, 0] },
          markArea: isLine && hl.size && k === 0 ? { silent: true, itemStyle: { color: "rgba(214,69,61,.09)" }, data: [...hl].map((h) => [{ xAxis: h }, { xAxis: h }]) } : undefined,
        })) };
      if (!isLine && spec.categories.length > 8 && spec.series.length === 1) opt.xAxis.axisLabel = { ...opt.xAxis.axisLabel, rotate: 35, interval: 0 };
    }
    const inst = echarts.init(area, null, { renderer: "svg" });
    inst.setOption(opt); charts.add(inst);
  }
  window.addEventListener("resize", () => charts.forEach((c) => c.resize()));

  /* ---------- tables */
  function table(res, title, maxRows) {
    const box = el("div", "tbl-wrap");
    box.appendChild(el("div", "chart-head", `<h4>${esc(title || res.purpose || res.label || "Query result")}</h4><span class="src">${esc(res.query_id)} · ${res.row_count} rows</span>`));
    const t = el("table", "tbl"), units = res.columns.map((c) => colUnit(c, res));
    let rows = res.rows.slice(), sortCol = -1, dir = 1;
    const draw = () => {
      t.innerHTML = `<thead><tr>${res.columns.map((c, i) => `<th data-i="${i}" class="${typeof rows[0]?.[i] === "number" ? "r" : ""}">${esc(c)}${i === sortCol ? (dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr></thead>` +
        `<tbody>${rows.slice(0, maxRows || 50).map((r) => `<tr>${r.map((v, i) => `<td class="${typeof v === "number" ? "r" : ""}">${fmt(v, units[i])}</td>`).join("")}</tr>`).join("")}</tbody>`;
    };
    t.addEventListener("click", (e) => {
      const th = e.target.closest("th"); if (!th) return;
      const i = +th.dataset.i; dir = sortCol === i ? -dir : 1; sortCol = i;
      rows.sort((a, b) => (a[i] > b[i] ? 1 : a[i] < b[i] ? -1 : 0) * dir); draw();
    });
    draw();
    const scroll = el("div", "tbl-scroll"); scroll.appendChild(t); box.appendChild(scroll);
    if (res.rows.length > (maxRows || 50)) box.appendChild(el("p", "muted small", `Showing ${maxRows || 50} of ${res.rows.length} rows.`));
    return box;
  }

  /* ---------- trace (tool calls as they happen) */
  const TOOL_LABEL = { list_tables: "List tables", describe_table: "Describe table", get_metric: "Governed metric", run_sql: "SQL query", decompose_change: "Mix vs rate decomposition", make_chart: "Build chart" };
  function argSummary(tool, a) {
    if (tool === "get_metric") return [a.metric, a.grain && "by " + a.grain, a.by && "by " + a.by, a.start && `${a.start}→${a.end || ""}`].filter(Boolean).join(" · ");
    if (tool === "decompose_change") return `${a.metric} by ${a.dimension}: ${(a.period_a || []).join("–")} vs ${(a.period_b || []).join("–")}`;
    if (tool === "run_sql") return a.purpose || "";
    if (tool === "make_chart") return `${a.chart_type} from ${a.query_id}`;
    if (tool === "describe_table") return a.table;
    return "";
  }
  function traceStep(list, ev) {
    const li = el("li", "step running", `<div class="step-h"><span class="tool">${esc(TOOL_LABEL[ev.tool] || ev.tool)}</span><span class="args">${esc(argSummary(ev.tool, ev.args || {}))}</span><span class="meta"></span></div>`);
    li.dataset.id = ev.id; list.appendChild(li); return li;
  }
  function traceResult(li, ev) {
    if (!li) return;
    li.classList.remove("running");
    const r = ev.result || {}, meta = li.querySelector(".meta");
    if (r.error) { li.classList.add("err"); meta.textContent = "refused"; li.appendChild(el("div", "step-b", `<p class="muted">${esc(r.error)}</p>`)); return; }
    if (r.query_id) {
      meta.textContent = `${r.query_id} · ${r.row_count} rows · ${r.ms} ms`;
      const d = el("details", "step-b"); d.innerHTML = `<summary>SQL</summary><pre><code>${esc(r.sql)}</code></pre>`;
      if (r.summary) d.innerHTML += `<p class="small muted">change ${fmt(r.summary.change, r.unit === "pct" ? "pp" : r.unit)} = mix ${fmt(r.summary.mix_effect, r.unit === "pct" ? "pp" : r.unit)} + rate ${fmt(r.summary.rate_effect, r.unit === "pct" ? "pp" : r.unit)}</p>`;
      li.appendChild(d);
    } else if (r.chart_id) meta.textContent = r.chart_id;
    else if (r.tables) meta.textContent = `${r.tables.length} tables`;
    else if (r.columns) meta.textContent = `${r.columns.length} columns`;
  }

  /* ---------- answer */
  function answer(box, ans, ctx, trace, stats) {
    const card = el("article", "answer");
    card.appendChild(el("p", "headline", md(ans.headline)));
    if (ans.kpis && ans.kpis.length) {
      const k = el("div", "kpis");
      ans.kpis.forEach((x) => k.appendChild(el("div", "kpi " + (x.tone || ""), `<span>${esc(x.label)}</span><b>${esc(x.value)}</b>${x.delta ? `<small>${esc(x.delta)}</small>` : ""}`)));
      card.appendChild(k);
    }
    (ans.blocks || []).forEach((b) => {
      if (b.kind === "text") card.appendChild(el("div", "prose", md(b.text)));
      else if (b.kind === "chart" && ctx.charts[b.chart_id]) { const c = el("figure", "chart"); card.appendChild(c); chart(c, ctx.charts[b.chart_id]); }
      else if (b.kind === "table" && ctx.results[b.query_id]) card.appendChild(table(ctx.results[b.query_id], b.title));
    });
    if (ans.root_causes && ans.root_causes.length) {
      const rc = el("div", "causes", "<h4>Root causes</h4>");
      const ol = el("ol");
      ans.root_causes.forEach((c) => ol.appendChild(el("li", "", `<div><b>${esc(c.cause)}</b> <span class="conf ${esc(c.confidence)}">${esc(c.confidence)} confidence</span></div><div class="small">${md(c.evidence)}${c.share_of_change ? md(c.share_of_change) : ""}</div>`)));
      rc.appendChild(ol); card.appendChild(rc);
    }
    if (ans.caveats && ans.caveats.length) card.appendChild(el("div", "caveats", `<h4>Caveats</h4><ul>${ans.caveats.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`));
    const foot = el("div", "answer-foot");
    if (trace) {
      const ok = trace.score >= 0.999;
      foot.appendChild(el("span", "badge " + (ok ? "ok" : "warn"), `${ok ? "✓" : "!"} ${trace.traced}/${trace.numbers} numbers traced to query results`));
      if (trace.untraced && trace.untraced.length) foot.appendChild(el("span", "small muted", "Untraced: " + trace.untraced.map(esc).join(", ")));
    }
    if (stats) foot.appendChild(el("span", "small muted", `${stats.mode === "demo" ? "Demo mode (scripted, no LLM)" : "Live agent"} · ${stats.tool_calls} tool calls · ${stats.seconds}s`));
    card.appendChild(foot);
    if (ans.follow_ups && ans.follow_ups.length) {
      const f = el("div", "followups");
      ans.follow_ups.forEach((q) => { const b = el("button", "chip", esc(q)); b.type = "button"; b.dataset.q = q; f.appendChild(b); });
      card.appendChild(f);
    }
    card.addEventListener("click", (e) => {
      const c = e.target.closest(".cite"); if (!c) return;
      const ref = c.dataset.ref, res = ctx.results[ref];
      const old = card.querySelector(".cite-pop"); if (old) old.remove();
      if (!res) return;
      const pop = el("div", "cite-pop"); pop.appendChild(el("button", "close", "×")); pop.appendChild(table(res, res.purpose || res.label, 12));
      pop.appendChild(el("details", "", `<summary>SQL</summary><pre><code>${esc(res.sql)}</code></pre>`));
      pop.querySelector(".close").onclick = () => pop.remove();
      c.closest(".prose, .causes, .headline")?.after(pop);
    });
    box.appendChild(card);
    return card;
  }

  window.SAA = { md, fmt, chart, table, traceStep, traceResult, answer, esc, el };
})();
