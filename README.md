# Senior AI Analyst

**An agent that investigates e-commerce problems like a senior analyst: it asks *why*, queries the data through MCP, and answers with charts, tables and evidence.**

`Agentic AI · MCP · SQL · LLM · FastAPI · Power BI`

> "I built a Senior AI Analyst. Ask it why a business metric moved, and it investigates the warehouse through MCP and comes
> back with the root cause, the charts and the SQL to prove it. And I measured how often it is right."

**Live showcase:** https://prernasingh-analytics.github.io/senior-ai-analyst/ (recorded investigations you can replay)

Data: [Olist Brazilian e-commerce](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce), 99,441 real orders, Sep 2016 to Oct 2018.

---

## What it does

A manager types *"Why did late deliveries spike in March 2018?"*. The analyst:

1. **confirms the symptom**: the late rate went from 5.7% in January to 19.0% in March 2018;
2. **splits the change into mix and rate**: only -0.1% of the rise came from the business shifting towards slower states. The states themselves got worse;
3. **follows the delivery journey**: sellers handed parcels over as fast as before, but carrier transit grew by 2.5 days while the promised delivery time was *cut* by 4.3 days;
4. **shows where it hurt and what it cost**: a state map, and the average review falling from 4.04 to 3.75 stars;
5. answers with **KPI tiles, charts, a sortable table, ranked root causes, caveats and follow-up questions**. Every number cites the query it came from, and a check confirms that **35/35 numbers trace back to a query result**.

![chat](docs/images/chat_late_spike.png)

## Architecture

```
Browser chat (HTML/CSS/JS + ECharts)
   │  POST /api/chat  ← Server-Sent Events: status, tool_call, tool_result, answer, done
FastAPI backend (app/main.py) ── traceability check on every answer (src/traceability.py)
   │
Analyst agent (OpenAI Agents SDK, src/agent.py) ── structured answer (src/answer.py)
   │  MCP over stdio
MCP server "senior-ai-analyst" (src/mcp_server.py) ── 6 read-only tools, guardrails, query log
   │
Analysis engine (src/core.py) + governed metrics (src/metrics.yaml)
   │  read-only, no file or network access
SQLite warehouse (data/warehouse.db, built by src/build_warehouse.py)
```

| MCP tool | What it does |
|---|---|
| `list_tables` | Tables, row counts, descriptions and the governed metrics |
| `describe_table` | Columns with business meaning (from the warehouse's own column descriptions) and 3 sample rows |
| `get_metric` | A governed metric (late rate, repeat rate, AOV…) by time grain and/or a dimension, with filters |
| `run_sql` | One read-only SELECT: single statement, no file functions, 10 s timeout, 500-row limit, 40-query budget, logged |
| `decompose_change` | Exact **mix vs rate** split of the change in an average metric between two periods, ranked by group |
| `make_chart` | Line, bar, stacked/grouped bar, scatter, heatmap, Brazil state grid or waterfall, built from a stored query result |

**Demo mode.** Without an OpenAI key the app still works: four scripted investigations run through the *same* MCP server
on the real data (`src/demo.py`). Only the plan and wording are scripted; every number is filled in from the tool results.
The UI labels these answers "Demo mode" so nobody mistakes them for the LLM.

## Why you can trust it

* **Traceability.** Every number in the answer is checked against the query results (directly, as a %, or as a difference or ratio of two results). The score is shown under every answer.
* **Governed metrics.** `metrics.yaml` defines each metric once. The agent must use `get_metric`, and the Power BI measures are checked against the same file: the build fails if they disagree.
* **Guardrails in code, not just in the prompt.** SQLite opens the file read-only, an authorizer lets queries only read tables, and SQL is checked before it runs. 22/22 attack queries are refused (`docs/evaluation.md`).
* **Prompt injection.** Review text is written by customers; the agent treats it as data, never instructions.

## Evaluation (`python eval/run_eval.py [--live]`)

| Check | Result |
|---|---|
| Guardrail attacks refused | **22/22** |
| Mix + rate = change (exact) | 30 random cases, max error 1e-6 |
| Governed metrics = hand-written SQL | 14/14 |
| Demo answers: numbers traced to a query | 97/97 |
| Live agent: 30 golden questions, 3 real incidents, 5 safety prompts | runs with an OpenAI key (`--live`) |

The golden set (`eval/golden.yaml`) has reference SQL for every question, so expected answers can never go stale. Several test
known traps: customers vs orders, lateness for undelivered orders, and the busiest day.

## Run it

```bash
cd senior-ai-analyst
pip install -r requirements.txt
python scripts/download_data.py          # Olist CSVs from Kaggle (needs a Kaggle API token)
python src/build_warehouse.py            # ~15 s → data/warehouse.db, docs/cleaning_log.md, docs/data_dictionary.md
uvicorn app.main:app                     # http://127.0.0.1:8000  (demo mode)
cp .env.example .env                     # add OPENAI_API_KEY for the live agent (never commit .env)
pytest -q                                # 33 tests
python eval/run_eval.py                  # docs/evaluation.md
python powerbi/build_pbip.py             # Power BI project + powerbi_data/*.csv
```

Use the MCP server from any MCP client (e.g. Claude Desktop), with the absolute paths filled in:

```json
{"mcpServers": {"senior-ai-analyst": {"command": "python", "args": ["<path>/senior-ai-analyst/src/mcp_server.py"]}}}
```

## Power BI

`powerbi/SeniorAIAnalyst.pbip` is a star schema (fact_orders, dim_date, dim_state, dim_sellers) with 19 DAX measures that
implement the governed metrics, and three pages: Delivery Health, Root Cause, Customer Impact. See `docs/POWERBI_GUIDE.md`.

## Data decisions (`docs/cleaning_log.md`)

* **Customers are people, not ids:** `customer_id` is created per order (99,441), but there are 96,096 real customers (`customer_unique_id`).
* **Geolocation:** 1,000,163 rows for 19,011 postcode prefixes, reduced to one median point per prefix before any join (otherwise joins multiply rows).
* **Lateness** only exists for the 96,470 delivered orders with a delivery date. **Late** means delivered on a later *calendar day* than promised: 6.8%. Comparing timestamps would give 8.1%, because the promise is a date at midnight.
* **Reviews:** the latest review per order (547 orders had more than one); 189 orders with impossible timestamps are excluded from stage timings.

## Files

| Path | What |
|---|---|
| `src/build_warehouse.py` | Raw CSV → SQLite star schema, column descriptions, cleaning log, data dictionary |
| `src/metrics.yaml` | 14 governed metrics |
| `src/core.py` | Guardrails, metrics, decomposition, charts (what the MCP tools call) |
| `src/mcp_server.py` | The MCP server |
| `src/agent.py`, `src/answer.py` | The OpenAI agent, its instructions and its structured answer |
| `src/demo.py` | Demo-mode investigations (no LLM) |
| `src/traceability.py` | The number checker |
| `app/` | FastAPI backend and the chat front end |
| `eval/` | Golden set and evaluation harness |
| `powerbi/` | PBIP generator and project |
| `site/` | Showcase page (GitHub Pages) |
| `docs/` | Findings, interview prep, Power BI guide, evaluation, data dictionary, plan |
