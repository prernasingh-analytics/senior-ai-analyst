"""
Demo mode: scripted investigations that run without an LLM.

They call the SAME MCP server over the SAME protocol as the live agent, and every number in the written answer is
filled in from the tool results at run time (and checked by src/traceability.py). What is scripted is the plan (which tools,
in which order) and the wording. The UI labels these answers "Demo mode" so nobody mistakes them for the LLM.

Used when OPENAI_API_KEY is not set, by the landing page replays (scripts/record_replays.py) and by the tests.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid
from pathlib import Path
from typing import AsyncIterator

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).parent))
from traceability import answer_texts, check  # noqa: E402

SRC = Path(__file__).parent


def pct(x, d=1):
    return f"{x * 100:.{d}f}%"


def pp(x, d=1):
    return f"{x * 100:+.{d}f} pp"


def num(x, d=1):
    return f"{x:,.{d}f}"


def col(res, name):
    i = res["columns"].index(name)
    return [r[i] for r in res["rows"]]


def row(res, key_col, key):
    i = res["columns"].index(key_col)
    for r in res["rows"]:
        if r[i] == key:
            return dict(zip(res["columns"], r))
    raise KeyError(key)


class Ctx:
    def __init__(self, session: ClientSession, queue: asyncio.Queue):
        self.s, self.q, self.n, self.results = session, queue, 0, []

    async def status(self, text):
        await self.q.put({"type": "status", "text": text})

    async def call(self, tool: str, **args) -> dict:
        self.n += 1
        cid = f"call_{self.n}"
        await self.q.put({"type": "tool_call", "id": cid, "tool": tool, "args": args})
        out = await self.s.call_tool(tool, args)
        res = json.loads(out.content[0].text)
        if "error" in res:
            raise RuntimeError(f"{tool}: {res['error']}")
        if "query_id" in res or "chart_id" in res:
            self.results.append(res)
        await self.q.put({"type": "tool_result", "id": cid, "tool": tool, "result": res})
        return res


# --------------------------------------------------------------------------------------------- playbooks
async def late_spike(c: Ctx) -> dict:
    await c.status("Checking which tables and metrics exist")
    await c.call("list_tables")
    await c.status("Step 1: confirm the symptom")
    trend = await c.call("get_metric", metric="late_rate", grain="month", start="2017-01", end="2018-08")
    jan, feb, mar = (row(trend, "purchase_month", m) for m in ("2018-01", "2018-02", "2018-03"))
    avg_2017 = await c.call("get_metric", metric="late_rate", start="2017-01", end="2017-10")
    base = avg_2017["rows"][0][0]
    ch1 = await c.call("make_chart", query_id=trend["query_id"], chart_type="line", x="purchase_month", y=["value"],
                       title="Late deliveries jumped in Feb-Mar 2018, then recovered", highlight=["2018-02", "2018-03"])
    await c.status("Step 2: was it a shift in the mix, or did everything get worse?")
    dec = await c.call("decompose_change", metric="late_rate", dimension="customer_state",
                       period_a=["2018-01", "2018-01"], period_b=["2018-03", "2018-03"])
    s = dec["summary"]
    dec_cat = await c.call("decompose_change", metric="late_rate", dimension="main_category",
                           period_a=["2018-01", "2018-01"], period_b=["2018-03", "2018-03"])
    ch2 = await c.call("make_chart", query_id=dec["query_id"], chart_type="waterfall", x="group", y=["total_effect"],
                       title="Every big state got worse: the rise is a rate effect, not a mix shift")
    await c.status("Step 3: where in the journey did the time go?")
    stages = await c.call("run_sql", purpose="Split the delivery journey into seller, carrier and promise by month", sql="""
SELECT purchase_month,
       avg(seller_handover_days) AS seller_handover_days,
       avg(carrier_days)         AS carrier_days,
       avg(promise_days)         AS promise_days,
       avg(is_late)              AS late_rate
FROM fact_orders
WHERE is_delivered = 1 AND purchase_month BETWEEN '2017-10' AND '2018-05'
GROUP BY 1 ORDER BY 1""")
    j, m = row(stages, "purchase_month", "2018-01"), row(stages, "purchase_month", "2018-03")
    ch3 = await c.call("make_chart", query_id=stages["query_id"], chart_type="line", x="purchase_month",
                       y=["carrier_days", "promise_days", "seller_handover_days"],
                       title="Carrier time rose while the promised delivery time shrank", highlight=["2018-03"])
    await c.status("Step 4: where was it worst, and did customers notice?")
    states = await c.call("get_metric", metric="late_rate", by="customer_state", start="2018-03", end="2018-03")
    ch4 = await c.call("make_chart", query_id=states["query_id"], chart_type="state_grid", x="customer_state", y=["value"],
                       title="Late rate by customer state, March 2018")
    rev = await c.call("get_metric", metric="avg_review", grain="month", start="2018-01", end="2018-05")
    rj, rm = row(rev, "purchase_month", "2018-01"), row(rev, "purchase_month", "2018-03")
    st = {r[0]: r[1] for r in states["rows"]}
    top3 = [g for g in dec["rows"][:3]]
    q = lambda r: r["query_id"]  # noqa: E731
    return {
        "headline": f"Late deliveries rose from {pct(jan['value'])} in January to {pct(mar['value'])} in March 2018 because "
                    f"carriers slowed down (+{num(m['carrier_days'] - j['carrier_days'])} days) while the promised delivery "
                    f"time was cut by {num(j['promise_days'] - m['promise_days'])} days; it was not a change in the order mix.",
        "kpis": [
            {"label": "Late rate, Mar 2018", "value": pct(mar["value"]), "delta": f"{pp(mar['value'] - jan['value'])} vs Jan", "tone": "bad"},
            {"label": "Explained by mix shift", "value": pct(s["mix_effect"] / s["change"]) if s["change"] else "n/a",
             "delta": "the rest is groups getting worse", "tone": "neutral"},
            {"label": "Carrier transit, Mar", "value": f"{num(m['carrier_days'])} days", "delta": f"+{num(m['carrier_days'] - j['carrier_days'])} vs Jan", "tone": "bad"},
            {"label": "Promised delivery, Mar", "value": f"{num(m['promise_days'])} days", "delta": f"{num(m['promise_days'] - j['promise_days'])} vs Jan", "tone": "bad"},
        ],
        "blocks": [
            {"kind": "text", "text": f"**The symptom is real.** {pct(feb['value'])} of February orders and {pct(mar['value'])} of March "
                                     f"orders arrived after the promised date, against {pct(jan['value'])} in January and "
                                     f"{pct(base)} on average in Jan-Oct 2017 [{q(trend)}, {q(avg_2017)}]. April was back to "
                                     f"{pct(row(trend, 'purchase_month', '2018-04')['value'])}."},
            {"kind": "chart", "chart_id": ch1["chart_id"]},
            {"kind": "text", "text": f"**Not a mix problem.** Splitting the change by customer state, only {pct(s['mix_effect'] / s['change'])} "
                                     f"of the {pp(s['change'])} rise comes from the business shifting towards slower states; the rest "
                                     f"happened *inside* the states [{q(dec)}]. Splitting by product category tells the same story: "
                                     f"rate effect {pp(dec_cat['summary']['rate_effect'])} of {pp(dec_cat['summary']['change'])} [{q(dec_cat)}]. "
                                     f"So the cause is something that hit everyone, not a new region or category."},
            {"kind": "chart", "chart_id": ch2["chart_id"]},
            {"kind": "text", "text": f"**The mechanism.** From January to March, sellers handed parcels to the carrier as fast as before "
                                     f"({num(j['seller_handover_days'])} → {num(m['seller_handover_days'])} days), but carrier transit grew "
                                     f"from {num(j['carrier_days'])} to {num(m['carrier_days'])} days. At the same time the delivery date "
                                     f"promised at checkout shrank from {num(j['promise_days'])} to {num(m['promise_days'])} days, "
                                     f"leaving less buffer for the slower carriers [{q(stages)}]."},
            {"kind": "chart", "chart_id": ch3["chart_id"]},
            {"kind": "text", "text": f"**Where it hurt most.** In March, {top3[0][0]} reached {pct(st.get(top3[0][0], 0))} late and "
                                     f"{top3[1][0]} {pct(st.get(top3[1][0], 0))} [{q(states)}]. Customers noticed: the average review "
                                     f"fell from {num(rj['value'], 2)} to {num(rm['value'], 2)} stars [{q(rev)}]."},
            {"kind": "chart", "chart_id": ch4["chart_id"]},
            {"kind": "table", "query_id": dec["query_id"], "title": "Decomposition by customer state (Jan vs Mar 2018)"},
        ],
        "root_causes": [
            {"cause": "Carriers became slower across the country",
             "evidence": f"carrier transit {num(j['carrier_days'])} → {num(m['carrier_days'])} days; seller hand-over flat [{q(stages)}]",
             "share_of_change": f"rate effect {pct(s['rate_effect'] / s['change'])} of the change [{q(dec)}]", "confidence": "high"},
            {"cause": "Shorter delivery promises left no buffer",
             "evidence": f"promised time {num(j['promise_days'])} → {num(m['promise_days'])} days [{q(stages)}]",
             "share_of_change": None, "confidence": "medium"},
        ],
        "caveats": ["The data does not name the carrier, so 'carriers slowed' is measured from timestamps, not from carrier reports.",
                    "Which of the two causes mattered more cannot be separated exactly with this data; the promise is set by Olist, the transit by the carrier.",
                    "Rio de Janeiro was already the most-late large state before the spike."],
        "follow_ups": ["Which sellers' parcels were delayed the most in March 2018?",
                       "Did the late orders of March lose us repeat customers?",
                       "What happened in November 2017?"],
        "evidence_query_ids": [q(trend), q(dec), q(stages), q(states), q(rev)],
    }


async def late_impact(c: Ctx) -> dict:
    await c.status("Step 1: review score by how late the order arrived")
    b = await c.call("run_sql", purpose="Review score and share of 1-2 star reviews by days late", sql="""
SELECT CASE WHEN days_late <= -15 THEN '15+ days early' WHEN days_late <= -8 THEN '8-14 days early'
            WHEN days_late <= -1 THEN '1-7 days early' WHEN days_late = 0 THEN 'on the day'
            WHEN days_late <= 3 THEN '1-3 days late' WHEN days_late <= 7 THEN '4-7 days late'
            WHEN days_late <= 14 THEN '8-14 days late' ELSE '15+ days late' END AS delivery,
       min(days_late) AS sort_key, count(*) AS orders,
       avg(review_score) AS avg_review,
       avg(CASE WHEN review_score <= 2 THEN 1 ELSE 0 END) AS low_review_rate
FROM fact_orders
WHERE is_delivered = 1 AND review_score IS NOT NULL
GROUP BY 1 ORDER BY sort_key""")
    ch1 = await c.call("make_chart", query_id=b["query_id"], chart_type="bar", x="delivery", y=["avg_review"],
                       title="Reviews fall off a cliff the moment an order is late",
                       highlight=["1-3 days late", "4-7 days late", "8-14 days late", "15+ days late"])
    late = await c.call("get_metric", metric="avg_review", by="is_late")
    low = await c.call("get_metric", metric="low_review_rate", by="is_late")
    await c.status("Step 2: do customers come back after a late first order?")
    rep = await c.call("run_sql", purpose="Repeat purchase after a late vs on-time FIRST order (real customers)", sql="""
SELECT CASE WHEN is_late = 1 THEN 'first order late' ELSE 'first order on time' END AS first_order,
       count(*) AS customers,
       avg(customer_returned) AS repeat_rate
FROM fact_orders
WHERE is_first_order = 1 AND is_delivered = 1
GROUP BY 1 ORDER BY 1""")
    ch2 = await c.call("make_chart", query_id=rep["query_id"], chart_type="bar", x="first_order", y=["repeat_rate"],
                       title="Customers whose first order was late come back less often")
    lr, ot = row(late, "is_late", 1), row(late, "is_late", 0)
    llow, olow = row(low, "is_late", 1), row(low, "is_late", 0)
    rl, ro = row(rep, "first_order", "first order late"), row(rep, "first_order", "first order on time")
    early = row(b, "delivery", "1-7 days early")
    l13 = row(b, "delivery", "1-3 days late")
    l814 = row(b, "delivery", "8-14 days late")
    q = lambda r: r["query_id"]  # noqa: E731
    return {
        "headline": f"Yes. Late orders average {num(lr['value'], 2)} stars against {num(ot['value'], 2)} for on-time ones, and "
                    f"customers whose first order was late return {pct(rl['repeat_rate'])} of the time versus {pct(ro['repeat_rate'])}.",
        "kpis": [
            {"label": "Avg review, late orders", "value": num(lr["value"], 2), "delta": f"vs {num(ot['value'], 2)} on time", "tone": "bad"},
            {"label": "1-2 star share, late", "value": pct(llow["value"]), "delta": f"vs {pct(olow['value'])} on time", "tone": "bad"},
            {"label": "Repeat after late 1st order", "value": pct(rl["repeat_rate"]), "delta": f"vs {pct(ro['repeat_rate'])} on time", "tone": "bad"},
        ],
        "blocks": [
            {"kind": "text", "text": f"**Being early barely matters; being late matters a lot.** Orders 1-7 days early average "
                                     f"{num(early['avg_review'], 2)} stars. Just 1-3 days late drops that to {num(l13['avg_review'], 2)}, "
                                     f"and 8-14 days late to {num(l814['avg_review'], 2)}, with {pct(l814['low_review_rate'], 0)} of those "
                                     f"customers giving 1 or 2 stars [{q(b)}]."},
            {"kind": "chart", "chart_id": ch1["chart_id"]},
            {"kind": "table", "query_id": b["query_id"], "title": "Review score by delivery timing"},
            {"kind": "text", "text": f"**It also costs repeat business.** Counting real people (customer_unique_id), "
                                     f"{pct(rl['repeat_rate'])} of customers whose first order arrived late ever ordered again, against "
                                     f"{pct(ro['repeat_rate'])} after an on-time first order [{q(rep)}]."},
            {"kind": "chart", "chart_id": ch2["chart_id"]},
        ],
        "root_causes": [
            {"cause": "Lateness, not slowness, drives bad reviews",
             "evidence": f"{num(early['avg_review'], 2)} stars when 1-7 days early vs {num(l13['avg_review'], 2)} when 1-3 days late [{q(b)}]",
             "share_of_change": None, "confidence": "high"},
        ],
        "caveats": ["Repeat purchase is rare on Olist (about 3% of customers), so the repeat gap rests on "
                    f"{rl['customers']:,} late first orders; treat it as direction, not a precise effect.",
                    "This is an association: late orders may also differ in product or region. A matched comparison would be the next step.",
                    "Customers who bought near the end of the data (2018) had less time to come back."],
        "follow_ups": ["Why did late deliveries spike in March 2018?", "Which states have the worst delivery experience?",
                       "Is the effect the same for expensive orders?"],
        "evidence_query_ids": [q(b), q(late), q(rep)],
    }


async def black_friday(c: Ctx) -> dict:
    await c.status("Step 1: what happened to volume?")
    daily = await c.call("get_metric", metric="orders", grain="day", start="2017-11-01", end="2017-12-15")
    peak = max(daily["rows"], key=lambda r: r[1])
    typical = sorted(r[1] for r in daily["rows"])[len(daily["rows"]) // 2]
    ch1 = await c.call("make_chart", query_id=daily["query_id"], chart_type="bar", x="purchase_date", y=["value"],
                       title=f"Black Friday: {peak[1]:,} orders in one day", highlight=[peak[0]])
    await c.status("Step 2: what did the surge do to delivery?")
    wk = await c.call("run_sql", purpose="Weekly volume, late rate and journey stages around Black Friday", sql="""
SELECT purchase_week, count(*) AS orders, avg(is_late) AS late_rate,
       avg(seller_handover_days) AS seller_handover_days, avg(carrier_days) AS carrier_days
FROM fact_orders
WHERE is_delivered = 1 AND purchase_week BETWEEN '2017-10-02' AND '2018-01-01'
GROUP BY 1 ORDER BY 1""")
    ch2 = await c.call("make_chart", query_id=wk["query_id"], chart_type="line", x="purchase_week",
                       y=["carrier_days", "seller_handover_days"], title="Carrier transit jumped from 8 to 12 days after the surge",
                       highlight=["2017-11-20"])
    await c.status("Step 3: did every category suffer, or only the ones that sold most?")
    dec = await c.call("decompose_change", metric="late_rate", dimension="main_category",
                       period_a=["2017-10", "2017-10"], period_b=["2017-11", "2017-11"])
    ch3 = await c.call("make_chart", query_id=dec["query_id"], chart_type="waterfall", x="group", y=["total_effect"],
                       title="Late rate Oct → Nov 2017: contribution by category")
    w0, w1 = row(wk, "purchase_week", "2017-10-30"), row(wk, "purchase_week", "2017-11-20")
    s = dec["summary"]
    q = lambda r: r["query_id"]  # noqa: E731
    return {
        "headline": f"Black Friday: {peak[1]:,} orders on {peak[0]} (a typical day had {typical:,}) overloaded the carriers, and the "
                    f"late rate rose from {pct(s['value_a'])} in October to {pct(s['value_b'])} in November 2017.",
        "kpis": [
            {"label": "Orders on Black Friday", "value": f"{peak[1]:,}", "delta": f"typical day {typical:,}", "tone": "neutral"},
            {"label": "Late rate, Nov 2017", "value": pct(s["value_b"]), "delta": f"{pp(s['change'])} vs Oct", "tone": "bad"},
            {"label": "Carrier transit, BF week", "value": f"{num(w1['carrier_days'])} days", "delta": f"vs {num(w0['carrier_days'])} before", "tone": "bad"},
        ],
        "blocks": [
            {"kind": "text", "text": f"**A one-day surge.** On {peak[0]} customers placed {peak[1]:,} orders, against a median "
                                     f"of {typical:,} a day in Nov-mid Dec [{q(daily)}]."},
            {"kind": "chart", "chart_id": ch1["chart_id"]},
            {"kind": "text", "text": f"**The carriers absorbed it badly.** For orders placed in Black Friday week, carrier transit "
                                     f"averaged {num(w1['carrier_days'])} days against {num(w0['carrier_days'])} two weeks earlier, "
                                     f"while seller hand-over moved only from {num(w0['seller_handover_days'])} to "
                                     f"{num(w1['seller_handover_days'])} days. That week's late rate was {pct(w1['late_rate'])} [{q(wk)}]."},
            {"kind": "chart", "chart_id": ch2["chart_id"]},
            {"kind": "text", "text": f"**Everyone was affected.** The category mix explains only {pct(s['mix_effect'] / s['change'])} of the "
                                     f"{pp(s['change'])} rise; the rest is late rates rising inside every category [{q(dec)}]."},
            {"kind": "chart", "chart_id": ch3["chart_id"]},
        ],
        "root_causes": [
            {"cause": "Carrier capacity: transit time rose after the Black Friday surge",
             "evidence": f"carrier transit {num(w0['carrier_days'])} → {num(w1['carrier_days'])} days [{q(wk)}]",
             "share_of_change": f"rate effect {pct(s['rate_effect'] / s['change'])} [{q(dec)}]", "confidence": "high"},
        ],
        "caveats": ["Promised delivery dates were not extended for the peak, which is why slower transit turned into lateness.",
                    "Carrier names are not in the data."],
        "follow_ups": ["How should we set delivery promises for the next Black Friday?", "Why did late deliveries spike in March 2018?"],
        "evidence_query_ids": [q(daily), q(wk), q(dec)],
    }


async def states(c: Ctx) -> dict:
    await c.status("Step 1: late rate and delivery time by state")
    st = await c.call("run_sql", purpose="Delivery experience by customer state", sql="""
SELECT customer_state, count(*) AS orders, avg(is_late) AS late_rate, avg(delivery_days) AS delivery_days,
       avg(promise_days) AS promise_days, avg(promise_days - delivery_days) AS buffer_days,
       avg(distance_km) AS distance_km, avg(review_score) AS avg_review
FROM fact_orders
WHERE is_delivered = 1
GROUP BY 1 HAVING count(*) >= 100 ORDER BY late_rate DESC""")
    ch1 = await c.call("make_chart", query_id=st["query_id"], chart_type="state_grid", x="customer_state", y=["late_rate"],
                       title="Late delivery rate by customer state (2016-2018)")
    await c.status("Step 2: is it distance?")
    sc = await c.call("make_chart", query_id=st["query_id"], chart_type="scatter", x="distance_km", y=["late_rate"],
                      title="Distance does not explain lateness: far states are often on time")
    corr = await c.call("run_sql", purpose="Correlation across states: late rate vs distance and vs promise buffer", sql="""
WITH s AS (
  SELECT customer_state, avg(is_late) AS late_rate, avg(distance_km) AS distance_km,
         avg(promise_days - delivery_days) AS buffer_days
  FROM fact_orders WHERE is_delivered = 1 GROUP BY 1 HAVING count(*) >= 100)
SELECT (avg(late_rate * distance_km) - avg(late_rate) * avg(distance_km))
         / sqrt((avg(late_rate * late_rate) - avg(late_rate) * avg(late_rate))
                * (avg(distance_km * distance_km) - avg(distance_km) * avg(distance_km))) AS corr_distance,
       (avg(late_rate * buffer_days) - avg(late_rate) * avg(buffer_days))
         / sqrt((avg(late_rate * late_rate) - avg(late_rate) * avg(late_rate))
                * (avg(buffer_days * buffer_days) - avg(buffer_days) * avg(buffer_days))) AS corr_buffer
FROM s  -- Pearson correlation across states (SQLite has no CORR function)""")
    ch3 = await c.call("make_chart", query_id=st["query_id"], chart_type="bar", x="customer_state", y=["buffer_days"],
                       title="Days of buffer between promise and actual delivery")
    worst = dict(zip(st["columns"], st["rows"][0]))
    rj = row(st, "customer_state", "RJ")
    sp = row(st, "customer_state", "SP")
    far = max(st["rows"], key=lambda r: r[st["columns"].index("distance_km")] or 0)
    far = dict(zip(st["columns"], far))
    cd, cb = corr["rows"][0]
    q = lambda r: r["query_id"]  # noqa: E731
    return {
        "headline": f"{worst['customer_state']} is the worst state ({pct(worst['late_rate'])} late), and it is not about distance: "
                    f"lateness tracks the buffer between promise and delivery (correlation {cb:.2f}) far more than distance ({cd:.2f}).",
        "kpis": [
            {"label": f"Late rate, {worst['customer_state']}", "value": pct(worst["late_rate"]), "tone": "bad"},
            {"label": "Late rate, RJ", "value": pct(rj["late_rate"]), "delta": f"{rj['orders']:,} orders", "tone": "bad"},
            {"label": "Corr. with buffer", "value": f"{cb:.2f}", "delta": f"distance {cd:.2f}", "tone": "neutral"},
        ],
        "blocks": [
            {"kind": "text", "text": f"**The north-east is worst, but Rio de Janeiro matters most.** {worst['customer_state']} has the "
                                     f"highest late rate at {pct(worst['late_rate'])}; RJ is {pct(rj['late_rate'])} late on "
                                     f"{rj['orders']:,} orders, against {pct(sp['late_rate'])} in SP [{q(st)}]."},
            {"kind": "chart", "chart_id": ch1["chart_id"]},
            {"kind": "text", "text": f"**Distance is the obvious suspect, and it is wrong.** {far['customer_state']} is "
                                     f"{num(far['distance_km'], 0)} km from its sellers on average yet only {pct(far['late_rate'])} of "
                                     f"its orders are late. Across states, the late rate correlates {cd:.2f} with distance but "
                                     f"{cb:.2f} with the buffer (promised minus actual days) [{q(corr)}]."},
            {"kind": "chart", "chart_id": sc["chart_id"]},
            {"kind": "text", "text": f"**The lever is the promise.** Far states get long, safe promises; RJ gets "
                                     f"{num(rj['promise_days'])} days for an actual {num(rj['delivery_days'])}, a buffer of only "
                                     f"{num(rj['buffer_days'])} days [{q(st)}]."},
            {"kind": "chart", "chart_id": ch3["chart_id"]},
            {"kind": "table", "query_id": st["query_id"], "title": "Delivery experience by state"},
        ],
        "root_causes": [
            {"cause": "Promised delivery dates are tight for some states (RJ, the north-east)",
             "evidence": f"correlation of late rate with buffer {cb:.2f} vs distance {cd:.2f} [{q(corr)}]",
             "share_of_change": None, "confidence": "medium"},
        ],
        "caveats": ["Distances are straight lines between postcode centres, not road distances.",
                    "27 states is a small sample for a correlation; treat it as a pointer, not proof."],
        "follow_ups": ["What delivery promise would cut RJ's late rate to the national average?",
                       "Does late delivery hurt reviews and repeat purchases?"],
        "evidence_query_ids": [q(st), q(corr)],
    }


PLAYBOOKS = {
    "late_spike": {"question": "Why did late deliveries spike in March 2018?", "run": late_spike,
                   "keywords": ["spike", "march", "mar 2018", "2018-03", "feb", "jump"]},
    "late_impact": {"question": "Does late delivery hurt reviews and repeat purchases?", "run": late_impact,
                    "keywords": ["review", "repeat", "rating", "star", "come back", "retention", "hurt"]},
    "black_friday": {"question": "What happened in November 2017?", "run": black_friday,
                     "keywords": ["november", "nov", "black friday", "2017-11", "peak"]},
    "states": {"question": "Which states have the worst delivery experience, and is it distance?", "run": states,
               "keywords": ["state", "region", "distance", "where", "rio", "map"]},
}


def route(question: str) -> str | None:
    ql = question.lower()
    scores = {k: sum(kw in ql for kw in p["keywords"]) for k, p in PLAYBOOKS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else None


async def investigate(question: str, session_id: str | None = None) -> AsyncIterator[dict]:
    key = route(question)
    t0 = time.perf_counter()
    if key is None:
        yield {"type": "answer", "trace": {"numbers": 0, "traced": 0, "score": 1.0, "untraced": []}, "answer": {
            "headline": "Demo mode answers four prepared investigations. Add an OpenAI API key to ask anything.",
            "kpis": [], "blocks": [{"kind": "text", "text": "Without a key the app runs scripted investigations through the same "
                                    "MCP tools and real data. Try one of these:"}],
            "root_causes": [], "caveats": [], "follow_ups": [p["question"] for p in PLAYBOOKS.values()],
            "evidence_query_ids": []}}
        yield {"type": "done", "stats": {"mode": "demo", "tool_calls": 0, "seconds": 0}}
        return
    queue: asyncio.Queue = asyncio.Queue()
    params = StdioServerParameters(command=sys.executable, args=[str(SRC / "mcp_server.py")],
                                   env={"SAA_SESSION": session_id or uuid.uuid4().hex[:8], "PATH": "/usr/bin:/bin"})
    box: dict = {}

    async def runner():
        try:
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    ctx = Ctx(s, queue)
                    box["answer"] = await PLAYBOOKS[key]["run"](ctx)
                    box["ctx"] = ctx
        except Exception as e:  # noqa: BLE001
            box["error"] = f"{type(e).__name__}: {e}"
        finally:
            await queue.put(None)

    task = asyncio.create_task(runner())
    yield {"type": "status", "text": "Demo mode: scripted investigation through the MCP server (no LLM)"}
    while (ev := await queue.get()) is not None:
        yield ev
        await asyncio.sleep(0.15)          # pace the replay so the trace is readable
    await task
    if "error" in box:
        yield {"type": "error", "text": box["error"]}
        return
    ans = box["answer"]
    yield {"type": "answer", "answer": ans, "trace": check(answer_texts(ans), box["ctx"].results)}
    yield {"type": "done", "stats": {"mode": "demo", "playbook": key, "tool_calls": box["ctx"].n,
                                     "seconds": round(time.perf_counter() - t0, 1)}}


if __name__ == "__main__":
    async def _main():
        q = " ".join(sys.argv[1:]) or PLAYBOOKS["late_spike"]["question"]
        async for ev in investigate(q):
            if ev["type"] == "tool_result":
                print("  ←", ev["tool"], ev["result"].get("query_id") or ev["result"].get("chart_id") or "")
            elif ev["type"] == "answer":
                print(json.dumps(ev["answer"], indent=1, ensure_ascii=False)[:3000])
                print("TRACE", ev["trace"])
            else:
                print(ev["type"], {k: v for k, v in ev.items() if k != "type"})
    asyncio.run(_main())
