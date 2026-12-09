"""Fast checks of the guardrails, the analysis engine, traceability and the API.  Run: pytest -q"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import METRICS, ToolError, Warehouse, check_sql  # noqa: E402
from traceability import check, numbers_in  # noqa: E402


@pytest.fixture(scope="module")
def w():
    return Warehouse(log_path=None, session="test")


@pytest.mark.parametrize("sql", ["DROP TABLE fact_orders", "select 1; delete from reviews", "SELECT * FROM read_csv('/etc/passwd')",
                                 "SELECT * FROM '/etc/passwd'", "SELECT getenv('HOME')", "COPY fact_orders TO 'x.csv'",
                                 "/* hi */ DELETE FROM fact_orders", "INSTALL httpfs", "SET threads = 1", ""])
def test_unsafe_sql_refused(sql):
    with pytest.raises(ToolError):
        check_sql(sql)


def test_safe_sql_allowed(w):
    assert check_sql("WITH x AS (SELECT 1 AS a) SELECT a FROM x -- note") .startswith("WITH")
    assert w.run_sql("SELECT 'drop; table' AS s")["rows"] == [["drop; table"]]   # keywords inside strings are fine


def test_row_limit(w):
    r = w.run_sql("SELECT order_id FROM fact_orders")
    assert r["row_count"] == 500 and r["truncated"]


def test_warehouse_is_read_only(w):
    import sqlite3
    with pytest.raises(sqlite3.Error):
        w.con.execute("CREATE TABLE analytics.x AS SELECT 1")


def test_database_refuses_unsafe_actions_even_without_check_sql(w):
    """The authorizer is the second wall: even SQL that skipped check_sql cannot attach files, use PRAGMA or write."""
    import sqlite3
    for sql in ["ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA analytics.journal_mode = WAL",
                "DELETE FROM analytics.fact_orders", "CREATE TEMP TABLE t AS SELECT 1"]:
        with pytest.raises(sqlite3.Error):
            w.con.execute(sql)
    assert w.con.execute("SELECT count(*) FROM fact_orders").fetchone()[0] == 99441


def test_file_is_opened_read_only():
    import sqlite3
    from core import DB_PATH
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("UPDATE fact_orders SET is_late = 0")


def test_customers_are_people(w):
    n_orders, n_people = w.con.execute("SELECT count(*), count(DISTINCT customer_unique_id) FROM fact_orders").fetchone()
    assert (n_orders, n_people) == (99441, 96096)


def test_lateness_only_for_delivered(w):
    assert w.con.execute("SELECT count(*) FROM fact_orders WHERE is_delivered = 0 AND is_late IS NOT NULL").fetchone()[0] == 0


def test_metric_matches_sql(w):
    v = w.get_metric("late_rate", filters={"customer_state": "RJ"}, start="2018-03", end="2018-03")["rows"][0][0]
    ref = w.con.execute("SELECT avg(is_late) FROM fact_orders WHERE is_delivered=1 AND customer_state='RJ' "
                        "AND purchase_month='2018-03'").fetchone()[0]
    assert abs(v - ref) < 1e-6


def test_metric_rejects_unknown_column(w):
    with pytest.raises(ToolError):
        w.get_metric("late_rate", by="customer_id; drop table x")


@pytest.mark.parametrize("metric", [k for k, v in METRICS.items() if v.get("decomposable")])
def test_decomposition_is_exact(w, metric):
    s = w.decompose_change(metric, "customer_state", ["2018-01", "2018-01"], ["2018-03", "2018-03"])["summary"]
    assert abs(s["mix_effect"] + s["rate_effect"] - s["change"]) < 1e-5


def test_march_2018_spike_is_a_rate_effect(w):
    s = w.decompose_change("late_rate", "customer_state", ["2018-01", "2018-01"], ["2018-03", "2018-03"])["summary"]
    assert s["change"] > 0.10 and abs(s["mix_effect"]) < 0.01


def test_chart_uses_real_rows(w):
    q = w.get_metric("orders", grain="month", start="2018-01", end="2018-03")
    c = w.make_chart(q["query_id"], "line", "purchase_month", ["value"])
    assert c["series"][0]["data"] == [r[1] for r in q["rows"]]
    with pytest.raises(ToolError):
        w.make_chart(q["query_id"], "line", "purchase_month", ["made_up_column"])


def test_traceability():
    res = [{"columns": ["m", "value"], "rows": [["2018-01", 0.057009], ["2018-03", 0.189633]]}]
    ok = check(["Late rate rose from 5.7% to 19.0% (+13.3 pp) in 2018-03"], res)
    assert ok["score"] == 1.0 and ok["numbers"] == 3
    bad = check(["Late rate rose to 23.4%"], res)
    assert bad["untraced"] == ["23.4"]
    assert numbers_in("2018-03 had 7 issues") == []


def test_api_demo_stream(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.get("/api/health").json()["mode"] == "demo"
    with c.stream("POST", "/api/chat", json={"question": "What happened in November 2017?"}) as r:
        body = "".join(r.iter_text())
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    answer = next(e for e in events if e.get("type") == "answer")
    assert answer["trace"]["score"] == 1.0
    assert any(e.get("type") == "tool_call" and e["tool"] == "decompose_change" for e in events)
