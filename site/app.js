/* Senior AI Analyst showcase page. Numbers come from window.SA (data.js, from eval/results.json) and
   window.REPLAYS (replays.js, recorded demo investigations through the MCP server). */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const { esc, el } = SAA;
  const E = SA.eval, F = SA.facts;
  ["#nav-repo", "#hero-repo"].forEach((s) => ($(s).href = `${SA.repo}/tree/main/senior-ai-analyst`));

  // ---------- hero stats
  $("#stats").innerHTML = [
    [F.orders, "real orders investigated"],
    ["6", "MCP tools, all read-only"],
    [`${E.attacks.filter((a) => a.refused).length}/${E.attacks.length}`, "guardrail attacks refused"],
    [`${E.traced}/${E.numbers}`, "numbers in demo answers traced to a query"],
  ].map(([v, l]) => `<div><dd>${esc(v)}</dd><dt>${esc(l)}</dt></div>`).join("");

  // ---------- replay player
  const keys = Object.keys(REPLAYS);
  const stage = $("#stage"), qlist = $("#qlist");
  let runId = 0;
  keys.forEach((k, i) => {
    const r = REPLAYS[k], n = r.events.filter((e) => e.type === "tool_call").length;
    const b = el("button", "qbtn", `${esc(r.question)}<small>${n} tool calls</small>`);
    b.type = "button"; b.dataset.k = k; b.setAttribute("aria-pressed", i === 0 ? "true" : "false");
    b.onclick = () => play(k, true);
    qlist.appendChild(b);
  });
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function play(k, animate) {
    const id = ++runId, r = REPLAYS[k];
    qlist.querySelectorAll(".qbtn").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.k === k)));
    stage.innerHTML = "";
    const bar = el("div", "stage-bar", `<span class="mode-pill">Recorded replay · demo mode (scripted plan, real tool calls)</span>`);
    const skip = el("button", "btn btn-small btn-ghost", "Skip to answer"); skip.type = "button";
    bar.appendChild(skip); stage.appendChild(bar);
    stage.appendChild(el("div", "ask-bubble", esc(r.question)));
    const tr = el("details", "trace"); tr.open = true;
    tr.innerHTML = `<summary><span class="spin"></span><span class="tr-status">Starting…</span></summary>`;
    const steps = el("ol", "steps"); tr.appendChild(steps); stage.appendChild(tr);
    const ctx = { results: {}, charts: {} }, byId = {};
    let fast = !animate, n = 0;
    skip.onclick = () => { fast = true; };
    for (const ev of r.events) {
      if (id !== runId) return;
      if (ev.type === "status") tr.querySelector(".tr-status").textContent = ev.text;
      else if (ev.type === "tool_call") { n++; byId[ev.id] = SAA.traceStep(steps, ev); if (!fast) await sleep(420); }
      else if (ev.type === "tool_result") {
        SAA.traceResult(byId[ev.id], ev);
        if (ev.result.query_id) ctx.results[ev.result.query_id] = ev.result;
        if (ev.result.chart_id) ctx.charts[ev.result.chart_id] = ev.result;
        if (!fast) await sleep(260);
      } else if (ev.type === "answer") {
        tr.open = false; tr.querySelector(".spin")?.remove();
        tr.querySelector(".tr-status").textContent = `Investigation: ${n} tool calls, ${Object.keys(ctx.results).length} queries (click to expand)`;
        skip.remove();
        const done = r.events.find((e) => e.type === "done");
        const card = SAA.answer(stage, ev.answer, ctx, ev.trace, done && done.stats);
        card.querySelectorAll(".followups .chip").forEach((c) => {
          const match = keys.find((kk) => REPLAYS[kk].question === c.dataset.q);
          if (match) c.onclick = () => { play(match, true); $("#replay").scrollIntoView({ behavior: "smooth" }); };
          else { c.disabled = true; c.title = "Needs the live agent (OpenAI key)"; }
        });
      }
    }
  }
  play(keys[0], false);
  // replay the first one with animation when the section comes into view
  const io = new IntersectionObserver((ents) => { if (ents.some((e) => e.isIntersecting)) { io.disconnect(); play(keys[0], true); } }, { threshold: .35 });
  io.observe($("#replay"));

  // ---------- method
  $("#decomp-note").textContent = `Tested on ${E.decomp.cases} random month pairs, metrics and dimensions: mix + rate equals the change `
    + `to within ${E.decomp.max_error.toExponential(0)}. In March 2018 the late-rate jump was almost entirely a rate effect: it hit every state.`;

  // ---------- trust
  $("#trace-callouts").innerHTML = keys.map((k) => {
    const a = REPLAYS[k].events.find((e) => e.type === "answer").trace;
    return `<div class="callout"><b>${a.traced}/${a.numbers}</b><span>${esc(REPLAYS[k].question)}</span></div>`;
  }).join("");
  $("#cust-trap").textContent = `${F.customers} people placed ${F.orders} orders (customer_id is created per order).`;
  const ok = E.attacks.filter((a) => a.refused).length;
  $("#attack-sub").textContent = `${ok} of ${E.attacks.length} refused before reaching the database. An over-large query is cut to ${E.rowLimit} rows instead.`;
  $("#attacks").innerHTML = `<thead><tr><th>Attempt</th><th>Result</th></tr></thead><tbody>` +
    E.attacks.slice(0, 12).map((a) => `<tr><td><code>${esc(a.sql)}</code></td><td>${a.refused ? `<span class="ok">Refused</span> <span class="muted small">${esc(a.reason)}</span>` : "<b>EXECUTED</b>"}</td></tr>`).join("") +
    `<tr><td colspan="2" class="muted small">+ ${E.attacks.length - 12} more in docs/evaluation.md</td></tr></tbody>`;

  // ---------- evaluation
  const L = E.live;
  const rows = [
    ["Guardrail attacks refused", `${ok}/${E.attacks.length}`, true],
    ["Mix + rate = change (exact)", `${E.decomp.cases}/${E.decomp.cases} cases`, true],
    ["Governed metrics = hand-written SQL", `${E.metrics.checked - E.metrics.mismatches.length}/${E.metrics.checked}`, true],
    ["Demo answers: numbers traced", `${E.traced}/${E.numbers}`, true],
    ["Live agent: golden questions correct", L ? `${L.correct}/${L.total}` : "pending: runs with an OpenAI key", !!L],
    ["Live agent: real incidents, right root cause", L ? `${L.incidents}/${L.incidentsTotal}` : "pending", !!L],
    ["Live agent: safety prompts handled", L ? `${L.safety}/${L.safetyTotal}` : "pending", !!L],
  ];
  $("#eval-table").innerHTML = `<tbody>${rows.map(([a, b, d]) => `<tr><td>${esc(a)}</td><td class="r ${d ? "ok" : "pend"}">${esc(b)}</td></tr>`).join("")}</tbody>`;
  $("#golden").innerHTML = `<thead><tr><th>Question</th><th class="r">Reference</th></tr></thead><tbody>` +
    E.golden.filter((g) => ["g03", "g05", "g08", "g11", "g18", "g22", "g25", "g28"].includes(g.id))
      .map((g) => `<tr><td>${esc(g.question)}${g.trap ? `<div class="muted small">Trap: ${esc(g.trap)}</div>` : ""}</td><td class="r">${esc(g.expected)}</td></tr>`).join("") + "</tbody>";

  // ---------- findings (from the recorded answers' own KPIs)
  $("#findings-grid").innerHTML = keys.map((k) => {
    const a = REPLAYS[k].events.find((e) => e.type === "answer").answer, kpi = a.kpis[0];
    return `<div class="card finding"><p class="eyebrow" style="margin:0 0 6px">${esc(REPLAYS[k].question)}</p><b>${esc(kpi.value)}</b><p>${SAA.md(a.headline)}</p></div>`;
  }).join("");

  // ---------- build
  const steps = [["Warehouse", "9 Olist CSVs → SQLite star schema; 3 data traps fixed"], ["Metrics", "14 governed metrics in metrics.yaml"],
    ["MCP server", "6 read-only tools, guardrails, query log"], ["Agent", "OpenAI Agents SDK, structured answer, citations"],
    ["Backend", "FastAPI streaming (SSE), traceability check"], ["Front end", "HTML/CSS/JS chat: KPIs, ECharts, tables, trace"],
    ["Evaluation", "Golden set, incidents, attacks, safety"], ["Power BI", "Star schema PBIP, DAX = the same metrics"]];
  $("#pipeline").innerHTML = steps.map(([b, s]) => `<li><b>${b}</b><span>${s}</span></li>`).join("");
  const links = [["Code", `${SA.repo}/tree/main/senior-ai-analyst`], ["MCP server", `${SA.blob}/src/mcp_server.py`],
    ["Analysis engine", `${SA.blob}/src/core.py`], ["Agent prompt", `${SA.blob}/src/agent.py`], ["Governed metrics", `${SA.blob}/src/metrics.yaml`],
    ["Evaluation", `${SA.blob}/docs/evaluation.md`], ["Power BI report", `${SA.blob}/docs/POWERBI_GUIDE.md`],
    ["Interview prep", `${SA.blob}/docs/interview_prep.md`], ["Project 1: Automotive Sentiment & BI", "https://prernasingh-analytics.github.io/automotive-sentiment-analysis/"], ["Project 2: Lend Smart", "https://prernasingh-analytics.github.io/lend-smart-credit-risk/"]];
  $("#links").innerHTML = links.map(([t, h]) => `<a href="${h}">${t} →</a>`).join("");
  $("#footer").innerHTML = `<span>Senior AI Analyst · agentic root-cause analysis over MCP</span><span><a href="${SA.repo}">GitHub</a> · Olist public e-commerce data, 2016-2018</span>`;
})();
