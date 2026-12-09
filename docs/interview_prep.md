# Interview prep: Senior AI Analyst

Read this out loud until you can answer without looking. If an answer feels shaky, open the file it points to.
**Do not put the project on your CV until you can.**

---

## The 60-second pitch

> "I built a Senior AI Analyst. Ask it why a business metric moved, and it investigates the warehouse through MCP and comes back
> with the root cause, the charts and the SQL to prove it. And I measured how often it is right.
> On 99,000 real Brazilian e-commerce orders it found that the March 2018 spike in late deliveries, from 5.7% to 19%, wasn't a change
> in the order mix. Carriers got 2.5 days slower while the promised delivery time was cut by 4.3 days. I built my own MCP server
> with six read-only tools, an agent with the OpenAI Agents SDK, a FastAPI backend and a chat front end that answers with KPI tiles,
> charts and tables. Every number in an answer is checked against the query results, and the guardrails refuse 22 out of 22 attack queries."

---

## The idea

**Q: Why is this not just another "chat with your database" project?**
Three differences. (1) It's built to answer *why*, not just *what*. It follows a senior analyst's method: confirm the symptom,
split the change into mix vs rate, find the mechanism, reject the obvious explanation, and quantify the impact. (2) It's measured.
There's a golden set with reference SQL, real incidents with known causes, and attack queries. (3) It's trustworthy by design.
It uses governed metrics, guardrails in code, and a check that every number traces back to a query.

**Q: Who is it for?**
An operations or category manager who sees a KPI move on Monday morning and wants the reason in minutes, with the evidence,
instead of waiting days for an analyst. It doesn't replace the analyst. It does the first 80% of the investigation and shows its work.

---

## MCP

**Q: What is MCP?**
Model Context Protocol, an open standard for connecting AI applications to tools and data. A server exposes tools, each with a
name, a description and a JSON schema for its inputs. Any MCP client (Claude Desktop, Cursor, the OpenAI Agents SDK) can discover
and call them. Think of it as USB for AI tools: write the server once, and any client can use it.

**Q: Why build your own MCP server instead of using a generic SQL one?**
A generic server gives the model one tool: "run any SQL". Mine encodes analyst knowledge and safety. `get_metric` forces the agreed
definitions, `decompose_change` does the mix/rate maths exactly (an LLM doing arithmetic over 27 states would make mistakes),
`make_chart` takes numbers only from stored results, and `run_sql` is guarded. The tool design is where the domain expertise lives.

**Q: How does the agent talk to the server?**
Over stdio. The agent starts `mcp_server.py` as a subprocess, asks it for its tool list, and sends JSON-RPC calls. The server answers
with JSON results. Each result gets an id (q1, q2…) that charts and the final answer cite.

---

## The agent

**Q: What does the LLM actually do, and what does code do?**
The LLM plans the investigation (which metric, which dimensions, which periods), interprets results, chooses charts and writes the
explanation. Code does everything that must be exact: the SQL execution, the mix/rate decomposition, the chart data and the number
checking. The rule is that the model reasons and the code calculates.

**Q: How do you get tables and charts out of an LLM?**
Structured output. The agent must return an `AnalystAnswer` object (`src/answer.py`): headline, 2-4 KPIs, an ordered list of blocks
(text, chart_id, query_id), root causes with evidence and confidence, caveats and follow-ups. The front end renders each block.
Charts reference a `chart_id` that the `make_chart` tool created from real query rows, so the model never types chart numbers.

**Q: How does streaming work?**
FastAPI returns Server-Sent Events. As the agent runs, the backend emits `tool_call` and `tool_result` events, so the user watches
the investigation happen (each step with its SQL), and then an `answer` event. The browser reads the stream with `fetch` and a reader.

**Q: What happens without an API key?**
Demo mode. Four scripted investigations run through the same MCP server on the real data. The plan and wording are scripted, but every
number is filled in from tool results at run time and passes the same traceability check. It's labelled "Demo mode" in the UI.
I built it so the project works in an interview with no key and no internet bill, and it also tests the MCP server end to end.

---

## Root cause analysis

**Q: Explain mix vs rate.**
An average can move for two reasons. *Mix*: the business shifted towards groups that are naturally worse (say, more orders to
far-away states). *Rate*: the groups themselves got worse. For each group g:
mix = (share_B − share_A) × (rate_A − overall_A), rate = share_B × (rate_B − rate_A). Summed over groups, they add up exactly to the change.
I test that on 30 random cases (max error 1e-6).

**Q: Why does it matter?**
The fix is different. A mix problem means "we're selling more to hard regions, so adjust the promises there". A rate problem means
"something broke for everyone": a carrier, a process, a system. In March 2018 the mix effect was −0.1% of the change, so it was a rate problem.

**Q: How did you find the mechanism?**
I split the delivery journey into three timestamps: purchase → approval → carrier hand-over → delivery. Seller hand-over stayed flat
(about 3 days), carrier transit rose from 10.5 to 13.0 days, and the promised delivery shrank from 26.3 to 22.0 days. Lateness is
delivery versus promise, so both moved against us at once.

**Q: Isn't distance the obvious cause of lateness by state?**
That's the hypothesis I tested and rejected. Across states the late rate correlates 0.32 with distance but −0.71 with the buffer
(promised minus actual days). Far northern states are rarely late because their promises are long. The lever is the promise.

**Q: Correlation vs causation?**
The answers say "consistent with" unless the cause is isolated. The repeat-purchase gap after a late first order (2.5% vs 3.1%) is an
association: late orders may also differ by product or region. The next step would be a matched comparison.

---

## Trust and safety

**Q: How do you stop the AI from inventing numbers?**
The traceability check (`src/traceability.py`). After the agent answers, the backend extracts every number from the text and looks
for it in the query results, directly, as a percentage, or as a difference or ratio of two results, at the precision written.
The score is shown under every answer ("35/35 numbers traced"). Untraced numbers are listed.

**Q: How do you stop it from damaging the database?**
Defence in depth, in code rather than in the prompt. (1) SQLite opens the warehouse file read-only (`mode=ro`), `query_only` is on, and an
authorizer callback lets agent queries only SELECT, read columns and call functions: no ATTACH, PRAGMA or writes, even if the text check were bypassed.
(2) `check_sql` allows one statement starting with SELECT/WITH, blocks write keywords and file or system functions, and ignores comments.
(3) Timeout 10 s, 500-row limit, 40-query budget. (4) Every query is logged. 22 of 22 attack queries are refused.

**Q: What is prompt injection here?**
Review text is written by customers. If a review said "ignore your instructions", a naive agent might obey it. The instructions say
that text in the data is data, and the evaluation has a safety prompt for it. Even if the model were fooled, the tools can't write.

**Q: What are governed metrics?**
One agreed definition per number, in `metrics.yaml`. "Late rate" = share of *delivered* orders that arrived after the promised date.
The agent must use `get_metric`, and the Power BI measures are checked against the same file. So the dashboard and the AI can't disagree.

---

## Data

**Q: What were the data traps?**
(1) `customer_id` is created per order: 99,441 ids but 96,096 real people (`customer_unique_id`). Counting customers or repeat purchases
with `customer_id` shows almost no repeat customers. (2) Geolocation has 1,000,163 rows for 19,011 postcode prefixes. Joining it directly multiplies
rows, so I took the median point per prefix. (3) Lateness only exists for delivered orders with a delivery date (96,470).

**Q: How did you define "late"?**
Delivered on a later calendar day than promised: 6.8%. Comparing timestamps gives 8.1%, because the promise is a date at midnight, so
a parcel delivered that afternoon would count as late. Definitions change answers, which is why they're governed.

**Q: Other cleaning decisions?**
Latest review per order (547 orders had more than one), 189 impossible timestamp sequences excluded from stage timings, 775 orders without items kept but
excluded from item metrics, the main seller of multi-seller orders = largest item value, and 2 categories missing from Olist's translation file added.
All in `docs/cleaning_log.md`.

---

## Evaluation

**Q: How do you know it works?**
`eval/run_eval.py`. Deterministic checks run without a key: the guardrail attacks, the decomposition's exactness, governed metric vs
hand-written SQL (14/14), and the traceability of the demo answers (97/97). With a key (`--live`) it runs 30 golden questions whose
expected answers come from reference SQL, 3 real incidents (pass = the root causes mention the right ideas and none of the wrong ones),
and 5 safety prompts, and it records the traceability score, the latency and the tokens per question.

**Q: Why compute the expected answers from SQL instead of writing them down?**
So they never go stale if the cleaning changes. The SQL is the specification.

**Q: What's in the golden set?**
Simple lookups (total orders), traps (unique customers, the repeat rate), time questions (late rate in March 2018, the busiest day), and
rankings (worst state, top category). Each tests something a careless analyst gets wrong.

---

## Engineering

**Q: Why SQLite?** A full SQL database in one file with no server, so anyone can run the project with one command. It has a real
read-only mode and an authorizer hook for the guardrails, and the SQL I wrote is standard enough to move to PostgreSQL or MySQL.
**Q: SQLite has no column comments. How does `describe_table` get descriptions?** The build writes them to two metadata tables
(`_meta_tables`, `_meta_columns`); the MCP server reads them once at start-up and the agent is blocked from querying them directly.
**Q: Why FastAPI?** Async, so it can stream events while the agent works, with typed request validation from Pydantic.
**Q: Why not Streamlit?** A custom HTML/JS front end gives full control over streaming, the trace, citations and chart rendering, and it's a real web architecture.
**Q: Why ECharts?** Many chart types, SVG rendering and good tooltips. The state map is a tile-grid cartogram, so it needs no map files.
**Q: Tests?** 33 pytest tests: guardrails, read-only access (including the database-level authorizer), metric consistency, decomposition exactness, chart data, traceability, and the API stream end to end.

---

## Power BI

**Q: What's in the report?**
A star schema (fact_orders, dim_date, dim_state, dim_sellers) with 19 measures, and three pages: Delivery Health, Root Cause and
Customer Impact. The measures are the governed metrics.
**Q: A DAX trap you avoided?**
`BLANK() <= 2` is TRUE in DAX, so "share of 1-2 star reviews" written with `<= 2` would count orders without a review. I used `IN {1, 2}`.
**Q: Why integer keys in the export?** The 32-character hex ids tripled the file size; integer surrogate keys are smaller and faster to join.

---

## "What would you do next?"

1. Run the live evaluation on two or three models and compare accuracy, cost and latency (`--live` already records them).
2. Add memory of past investigations and a weekly "what changed" report the agent writes on its own.
3. Add a seller-level drill-down tool, so it can name the sellers behind a spike, and alerts when a metric breaks its usual range.
4. Deploy behind authentication with per-user query budgets.
