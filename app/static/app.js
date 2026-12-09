/* Senior AI Analyst chat: sends the question, reads the Server-Sent Events stream, renders trace + answer. */
(function () {
  "use strict";
  const { el, esc } = SAA;
  const $ = (s) => document.querySelector(s);
  const thread = $("#thread"), form = $("#ask"), input = $("#q"), send = $("#send");
  const history = [];
  let busy = false;

  async function boot() {
    try {
      const h = await (await fetch("/api/health")).json();
      const live = h.mode === "live";
      $("#mode").className = "mode " + h.mode;
      $("#mode").textContent = live ? "Live agent" : "Demo mode";
      $("#mode").title = live ? `OpenAI agent (${h.model})` : "No OpenAI key: scripted investigations through the same MCP tools";
      const ex = await (await fetch("/api/examples")).json();
      const list = $("#examples");
      [...ex.demo, ...(live ? ex.live : [])].forEach((q) => { const b = el("button", "chip", esc(q)); b.type = "button"; b.dataset.q = q; list.appendChild(b); });
      const m = await (await fetch("/api/metrics")).json();
      $("#metrics").innerHTML = Object.entries(m).map(([k, v]) => `<li title="${esc(v.description)}"><code>${esc(k)}</code> ${esc(v.label)}</li>`).join("");
    } catch (e) { $("#mode").textContent = "Backend offline"; }
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest(".chip[data-q]");
    if (b && !busy) { input.value = b.dataset.q; ask(); }
  });
  form.addEventListener("submit", (e) => { e.preventDefault(); ask(); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });

  async function ask() {
    const q = input.value.trim();
    if (!q || busy) return;
    busy = true; send.disabled = true; input.value = "";
    $("#welcome")?.remove();
    thread.appendChild(el("div", "msg user", esc(q)));
    const turn = el("div", "msg bot");
    const tr = el("details", "trace"); tr.open = true;
    tr.innerHTML = `<summary><span class="spin"></span><span class="tr-status">Thinking…</span></summary>`;
    const steps = el("ol", "steps"); tr.appendChild(steps);
    turn.appendChild(tr); thread.appendChild(turn); turn.scrollIntoView({ behavior: "smooth", block: "start" });
    const ctx = { results: {}, charts: {} }, byId = {};
    let ans = null, trace = null, stats = null, nCalls = 0;
    try {
      const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, history }) });
      if (!res.ok) throw new Error(`Server returned ${res.status}`);
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
          const type = (chunk.match(/^event: (.*)$/m) || [])[1];
          const data = (chunk.match(/^data: (.*)$/m) || [])[1];
          if (!type || !data) continue;
          const ev = JSON.parse(data);
          if (type === "status") tr.querySelector(".tr-status").textContent = ev.text;
          else if (type === "tool_call") { nCalls++; byId[ev.id] = SAA.traceStep(steps, ev); tr.querySelector(".tr-status").textContent = `Investigating… ${nCalls} tool call${nCalls > 1 ? "s" : ""}`; }
          else if (type === "tool_result") {
            SAA.traceResult(byId[ev.id], ev);
            if (ev.result.query_id) ctx.results[ev.result.query_id] = ev.result;
            if (ev.result.chart_id) ctx.charts[ev.result.chart_id] = ev.result;
          } else if (type === "answer") { ans = ev.answer; trace = ev.trace; }
          else if (type === "done") stats = ev.stats;
          else if (type === "error") throw new Error(ev.text);
        }
      }
      tr.open = false;
      tr.querySelector(".spin").remove();
      tr.querySelector(".tr-status").textContent = `Investigation: ${nCalls} tool calls, ${Object.keys(ctx.results).length} queries`;
      if (ans) {
        SAA.answer(turn, ans, ctx, trace, stats);
        history.push({ role: "user", content: q }, { role: "assistant", content: ans.headline });
        history.splice(0, Math.max(0, history.length - 12));
      }
    } catch (e) {
      tr.querySelector(".spin")?.remove();
      tr.querySelector(".tr-status").textContent = "Stopped";
      turn.appendChild(el("div", "error", esc(e.message || e)));
    } finally { busy = false; send.disabled = false; input.focus(); }
  }

  boot();
})();
