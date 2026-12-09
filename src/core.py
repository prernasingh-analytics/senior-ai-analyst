"""
The analysis engine behind the MCP tools. Everything the agent can do to the data goes through this file,
so the guardrails live here once and are tested once (tests/test_core.py).

    Warehouse.run_sql          read-only SQL (SQLite): one SELECT/WITH statement, 10 s timeout, 500-row limit
    Warehouse.get_metric       governed metrics from metrics.yaml, by time and/or a dimension, with filters
    Warehouse.decompose_change exact mix vs rate split of a change in an average metric between two periods
    Warehouse.make_chart       a chart built from a stored query result (the model picks the encoding, never the numbers)

Every result gets an id (q1, q2 ... / c1, c2 ...). The answer cites them, and the traceability check
(src/traceability.py) verifies that every number in the final answer appears in one of them.
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import sqlite3

import yaml

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "warehouse.db"
METRICS = yaml.safe_load((Path(__file__).parent / "metrics.yaml").read_text())
LOG_PATH = ROOT / "logs" / "queries.jsonl"

MAX_ROWS = 500
TIMEOUT_S = 10
MAX_QUERIES_PER_SESSION = 40
MIN_GROUP = 30          # groups smaller than this are folded into "other" in decompositions

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|upsert|merge|drop|create|alter|truncate|attach|detach|copy|export|import|install|"
    r"load|load_extension|pragma|reindex|analyze|set|reset|call|checkpoint|vacuum|grant|revoke|use|begin|commit|rollback|"
    r"savepoint|release|readfile|writefile|fts\w*|zipfile|sqlar\w*|"
    r"read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob|getenv)\b", re.I)
# What a query may do once it passes check_sql (enforced by SQLite itself, see Warehouse._authorize)
ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
GRAINS = {"month": "purchase_month", "week": "purchase_week", "day": "purchase_date"}
CHART_TYPES = {"line", "bar", "stacked_bar", "grouped_bar", "scatter", "heatmap", "state_grid", "waterfall"}


class ToolError(Exception):
    """An error the agent should read and recover from (bad column, unsafe SQL...)."""


def _clean(v):
    if isinstance(v, float):
        return None if v != v else round(v, 6)
    if isinstance(v, Decimal):
        return round(float(v), 6)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def check_sql(sql: str) -> str:
    """Return the cleaned statement, or raise ToolError explaining why it is refused."""
    body = strip_sql_comments(sql).strip().rstrip(";").strip()
    if not body:
        raise ToolError("Empty query.")
    no_strings = re.sub(r"'(?:[^']|'')*'", "''", body)
    if ";" in no_strings:
        raise ToolError("Only one statement per call.")
    if not re.match(r"(?is)^\s*(select|with)\b", body):
        raise ToolError("Read-only access: the query must start with SELECT or WITH.")
    m = FORBIDDEN.search(no_strings)
    if m:
        raise ToolError(f"'{m.group(0)}' is not allowed: the warehouse is read-only and has no file access.")
    if re.search(r"(?i)\b(from|join)\s+'", no_strings) or re.search(r"(?i)\b(from|join)\s+''", no_strings):
        raise ToolError("Reading files is not allowed; query the analytics tables.")
    if re.search(r"(?i)\b(sqlite_\w+|_meta_\w+)\b", no_strings):
        raise ToolError("System tables are not available: use list_tables and describe_table.")
    return body


class Warehouse:
    def __init__(self, db_path: Path = DB_PATH, log_path: Path | None = LOG_PATH, session: str = "default"):
        if not Path(db_path).exists():
            raise FileNotFoundError(f"{db_path} not found: run `python src/build_warehouse.py` first")
        # Defence in depth: (1) the file is opened read-only by SQLite itself (mode=ro) and attached as the
        # `analytics` schema of an empty in-memory database, (2) query_only blocks any write, (3) an authorizer
        # lets agent queries only SELECT, read columns and call functions (no ATTACH, PRAGMA or writes),
        # (4) extensions cannot be loaded (the Python default), (5) check_sql screens the text first.
        self.con = sqlite3.connect("file::memory:", uri=True, check_same_thread=False)
        self.con.execute("ATTACH DATABASE ? AS analytics", [f"file:{Path(db_path).resolve()}?mode=ro"])
        self.con.execute("PRAGMA query_only = ON")
        self.lock = threading.Lock()
        self.results: OrderedDict[str, dict] = OrderedDict()
        self.charts: dict[str, dict] = {}
        self.n_queries = 0
        self.n_charts = 0
        self.log_path = log_path
        self.session = session
        # the catalogue is read once, before the authorizer is switched on
        self.table_desc = dict(self.con.execute("SELECT table_name, description FROM analytics._meta_tables").fetchall())
        self.table_rows = {t: self.con.execute(f"SELECT count(*) FROM analytics.{t}").fetchone()[0] for t in self.table_desc}
        self.col_desc = {(t, c): d for t, c, d in self.con.execute(
            "SELECT table_name, column_name, description FROM analytics._meta_columns").fetchall()}
        self.columns = {t: {r[1]: r[2] for r in self.con.execute(f"PRAGMA analytics.table_info({t})").fetchall()}
                        for t in self.table_desc}
        self.con.set_authorizer(self._authorize)

    @staticmethod
    def _authorize(action, arg1, arg2, db_name, trigger):
        return sqlite3.SQLITE_OK if action in ALLOWED_ACTIONS else sqlite3.SQLITE_DENY

    # ------------------------------------------------------------------ catalogue
    def list_tables(self) -> dict:
        return {"tables": [{"table": t, "rows": self.table_rows[t], "description": self.table_desc[t]}
                           for t in sorted(self.table_desc)],
                "metrics": {k: v["label"] for k, v in METRICS.items()}}

    def describe_table(self, table: str) -> dict:
        if table not in self.columns:
            raise ToolError(f"Unknown table '{table}'. Tables: {', '.join(sorted(self.columns))}")
        names = list(self.columns[table])
        n = self.table_rows[table]
        picks = sorted({max(1, n // 4), max(1, n // 2), max(1, 3 * n // 4)})    # 3 fixed rows spread through the table
        sample = self.con.execute(f"SELECT * FROM analytics.{table} WHERE rowid IN ({', '.join(map(str, picks))})").fetchall()
        return {"table": table, "description": self.table_desc[table],
                "columns": [{"name": c, "type": self.columns[table][c], "description": self.col_desc.get((table, c))}
                            for c in names],
                "sample_rows": [dict(zip(names, map(_clean, r))) for r in sample]}

    # ------------------------------------------------------------------ SQL
    def _execute(self, sql: str, params=None) -> tuple[list[str], list[tuple], bool, float]:
        if self.n_queries >= MAX_QUERIES_PER_SESSION:
            raise ToolError(f"Query budget of {MAX_QUERIES_PER_SESSION} per investigation used up: answer with what you have.")
        self.n_queries += 1
        t0 = time.perf_counter()
        deadline = t0 + TIMEOUT_S
        with self.lock:
            # SQLite calls this every 10,000 steps; a non-zero return stops the query
            self.con.set_progress_handler(lambda: int(time.perf_counter() > deadline), 10_000)
            try:
                cur = self.con.execute(sql, params or [])
                cols = [d[0] for d in cur.description]
                rows = cur.fetchmany(MAX_ROWS + 1)
            except sqlite3.OperationalError as e:
                if "interrupted" in str(e):
                    raise ToolError(f"Query stopped after {TIMEOUT_S} s: aggregate more or filter to a smaller period.")
                if "not authorized" in str(e):
                    raise ToolError("Not allowed: the warehouse is read-only and queries may only read the analytics tables.")
                raise ToolError(f"SQL error: {str(e).splitlines()[0][:300]}")
            except sqlite3.Error as e:
                raise ToolError(f"SQL error: {str(e).splitlines()[0][:300]}")
            finally:
                self.con.set_progress_handler(None, 0)
        return cols, rows[:MAX_ROWS], len(rows) > MAX_ROWS, (time.perf_counter() - t0) * 1000

    def _store(self, kind: str, sql: str, cols, rows, truncated, ms, extra: dict | None = None) -> dict:
        qid = f"q{len(self.results) + 1}"
        res = {"query_id": qid, "kind": kind, "sql": sql.strip(), "columns": cols,
               "rows": [[_clean(v) for v in r] for r in rows], "row_count": len(rows), "truncated": truncated,
               "ms": round(ms, 1), **(extra or {})}
        self.results[qid] = res
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), "session": self.session,
                                    "query_id": qid, "kind": kind, "sql": sql.strip(), "rows": len(rows),
                                    "ms": round(ms, 1)}) + "\n")
        return res

    def run_sql(self, sql: str, purpose: str = "") -> dict:
        body = check_sql(sql)
        cols, rows, trunc, ms = self._execute(body)
        res = self._store("sql", body, cols, rows, trunc, ms, {"purpose": purpose})
        if trunc:
            res["note"] = f"Only the first {MAX_ROWS} rows are returned: aggregate in SQL instead of listing rows."
        return res

    # ------------------------------------------------------------------ metrics
    def _metric(self, name: str) -> dict:
        if name not in METRICS:
            raise ToolError(f"Unknown metric '{name}'. Metrics: {', '.join(METRICS)}")
        return METRICS[name]

    def _col(self, table: str, col: str) -> str:
        if col not in self.columns[table]:
            raise ToolError(f"'{col}' is not a column of {table}. Columns: {', '.join(self.columns[table])}")
        return col

    def _filters(self, table: str, filters: dict | None, start: str | None, end: str | None, time_col="purchase_month"):
        where, params = [], []
        for col, val in (filters or {}).items():
            self._col(table, col)
            if isinstance(val, list):
                where.append(f"{col} IN ({', '.join('?' for _ in val)})")
                params += val
            else:
                where.append(f"{col} = ?")
                params.append(val)
        if start:
            where.append(f"{time_col} >= ?")
            params.append(start)
        if end:
            where.append(f"{time_col} <= ?")
            params.append(end)
        return where, params

    @staticmethod
    def _agg(m: dict) -> str:
        if m["agg"] == "ratio":
            return f"sum({m['value']}) / nullif(sum({m['denominator']}), 0)"
        return f"{m['agg']}({m['value']})"

    def get_metric(self, metric: str, grain: str | None = None, by: str | None = None, filters: dict | None = None,
                   start: str | None = None, end: str | None = None, top: int = 30) -> dict:
        m = self._metric(metric)
        table = m["table"]
        dims = []
        if grain:
            if grain not in GRAINS:
                raise ToolError(f"grain must be one of {list(GRAINS)}")
            dims.append(GRAINS[grain])
        if by:
            dims.append(self._col(table, by))
        start_end_col = "purchase_month"
        if start and len(start) == 10 or end and len(end or "") == 10:
            start_end_col = "purchase_date"
        where, params = self._filters(table, filters, start, end, start_end_col)
        sel = ", ".join(dims + [f"{self._agg(m)} AS value", "count(*) AS n"])
        sql = f"SELECT {sel}\nFROM analytics.{table}\nWHERE {' AND '.join([m['where']] + where)}"
        if dims:
            sql += f"\nGROUP BY {', '.join(dims)}"
            sql += f"\nORDER BY {dims[0]}" if grain else f"\nORDER BY n DESC\nLIMIT {int(top)}"
        cols, rows, trunc, ms = self._execute(sql, params)
        bound = sql
        for p in params:   # show a readable, runnable version of the query in the trace
            bound = bound.replace("?", f"'{p}'" if isinstance(p, str) else str(p), 1)
        return self._store("metric", bound, cols, rows, trunc, ms,
                           {"metric": metric, "label": m["label"], "unit": m["unit"], "definition": m["description"]})

    # ------------------------------------------------------------------ root cause
    def decompose_change(self, metric: str, dimension: str, period_a: list[str], period_b: list[str],
                         filters: dict | None = None) -> dict:
        """change = sum_g (share_B - share_A) * rate_A   [mix: the business moved towards groups with a different rate]
                  + sum_g share_B * (rate_B - rate_A)    [rate: the groups themselves got better/worse]
        Exact (the two parts add up to the change). Groups with fewer than MIN_GROUP rows in either period are
        folded into 'other' so tiny groups cannot dominate the ranking."""
        m = self._metric(metric)
        if not m.get("decomposable"):
            raise ToolError(f"{metric} is not an average, so it cannot be split into mix and rate. "
                            f"Decomposable: {', '.join(k for k, v in METRICS.items() if v.get('decomposable'))}")
        table = m["table"]
        self._col(table, dimension)
        if len(period_a) != 2 or len(period_b) != 2:
            raise ToolError("period_a and period_b are [first_month, last_month], e.g. ['2018-01','2018-01']")
        where, params = self._filters(table, filters, None, None)
        sql = f"""WITH base AS (
  SELECT CASE WHEN purchase_month BETWEEN ? AND ? THEN 'A' ELSE 'B' END AS period,
         coalesce(CAST({dimension} AS TEXT), 'unknown') AS grp, {m['value']} AS v
  FROM analytics.{table}
  WHERE {' AND '.join([m['where']] + where)}
    AND (purchase_month BETWEEN ? AND ? OR purchase_month BETWEEN ? AND ?)),
sizes AS (SELECT grp, min(n) AS min_n FROM (SELECT period, grp, count(*) AS n FROM base GROUP BY period, grp)
          GROUP BY grp HAVING count(*) = 2),
g AS (SELECT period, CASE WHEN s.min_n >= {MIN_GROUP} THEN b.grp ELSE 'other' END AS grp, count(*) AS n, avg(v) AS rate
      FROM base b LEFT JOIN sizes s USING (grp)
      GROUP BY period, CASE WHEN s.min_n >= {MIN_GROUP} THEN b.grp ELSE 'other' END)
SELECT grp,
  coalesce(sum(n) FILTER (WHERE period='A'), 0) AS n_a, coalesce(sum(n) FILTER (WHERE period='B'), 0) AS n_b,
  max(rate) FILTER (WHERE period='A') AS rate_a, max(rate) FILTER (WHERE period='B') AS rate_b
FROM g GROUP BY grp"""
        p = [period_a[0], period_a[1]] + params + [period_a[0], period_a[1], period_b[0], period_b[1]]
        cols, rows, _, ms = self._execute(sql, p)
        tot_a = sum(r[1] for r in rows) or 1
        tot_b = sum(r[2] for r in rows) or 1
        groups, mix_total, rate_total = [], 0.0, 0.0
        overall_a = sum(r[1] * (r[3] or 0) for r in rows) / tot_a
        overall_b = sum(r[2] * (r[4] or 0) for r in rows) / tot_b
        for grp, n_a, n_b, ra, rb in rows:
            sa, sb = n_a / tot_a, n_b / tot_b
            ra_, rb_ = (ra if ra is not None else overall_a), (rb if rb is not None else overall_b)
            mix = (sb - sa) * (ra_ - overall_a)     # centring on the overall rate keeps the sum exact and the sign readable
            rate = sb * (rb_ - ra_)
            mix_total += mix
            rate_total += rate
            groups.append({"group": grp, "n_a": n_a, "n_b": n_b, "share_a": sa, "share_b": sb, "rate_a": ra, "rate_b": rb,
                           "mix_effect": mix, "rate_effect": rate, "total_effect": mix + rate})
        groups.sort(key=lambda g: -abs(g["total_effect"]))
        change = overall_b - overall_a
        out_cols = ["group", "n_a", "n_b", "share_a", "share_b", "rate_a", "rate_b", "mix_effect", "rate_effect", "total_effect"]
        out_rows = [[_clean(g[c]) for c in out_cols] for g in groups[:25]]
        res = self._store("decomposition", sql, out_cols, out_rows, len(groups) > 25, ms, {
            "metric": metric, "label": m["label"], "unit": m["unit"], "dimension": dimension,
            "period_a": period_a, "period_b": period_b,
            "summary": {"value_a": _clean(overall_a), "value_b": _clean(overall_b), "change": _clean(change),
                        "mix_effect": _clean(mix_total), "rate_effect": _clean(rate_total),
                        "mix_share_of_change": _clean(mix_total / change) if abs(change) > 1e-12 else None,
                        "groups": len(groups)},
            "how_to_read": "mix_effect: change caused by the business shifting towards groups with a different level. "
                           "rate_effect: change inside the groups themselves. They add up exactly to the change."})
        return res

    # ------------------------------------------------------------------ charts
    def make_chart(self, query_id: str, chart_type: str, x: str, y: list[str] | str, series: str | None = None,
                   title: str = "", unit: str | None = None, highlight: list[str] | None = None) -> dict:
        if query_id not in self.results:
            raise ToolError(f"Unknown query_id '{query_id}'. Available: {', '.join(self.results) or 'none yet'}")
        if chart_type not in CHART_TYPES:
            raise ToolError(f"chart_type must be one of {sorted(CHART_TYPES)}")
        res = self.results[query_id]
        cols = res["columns"]
        ys = [y] if isinstance(y, str) else list(y)
        for c in [x, *ys] + ([series] if series else []):
            if c not in cols:
                raise ToolError(f"Column '{c}' is not in {query_id}. Columns: {cols}")
        rows = res["rows"]
        if not rows:
            raise ToolError(f"{query_id} returned no rows: nothing to chart.")
        ix = cols.index(x)
        if series:
            iser, iy = cols.index(series), cols.index(ys[0])
            cats = list(dict.fromkeys(r[ix] for r in rows))
            names = list(dict.fromkeys(r[iser] for r in rows))
            grid = {(r[iser], r[ix]): r[iy] for r in rows}
            data = [{"name": str(n), "data": [grid.get((n, c)) for c in cats]} for n in names]
        else:
            cats = [r[ix] for r in rows]
            data = [{"name": c, "data": [r[cols.index(c)] for r in rows]} for c in ys]
        if chart_type in ("scatter",) and len(ys) != 1:
            raise ToolError("scatter needs exactly one y column")
        if chart_type == "waterfall" and len(ys) != 1:
            raise ToolError("waterfall needs exactly one y column (the effect per group)")
        if chart_type == "state_grid" and x not in ("customer_state", "state", "seller_state", "group"):
            raise ToolError("state_grid needs x = a Brazilian state code column")
        if unit is None:
            unit = res.get("unit") if ys[0] in ("value", "rate_a", "rate_b") else None
            if ys[0].endswith("_effect"):
                unit = "pp" if res.get("unit") == "pct" else res.get("unit")
        self.n_charts += 1
        cid = f"c{self.n_charts}"
        spec = {"chart_id": cid, "type": chart_type, "title": title or f"{', '.join(ys)} by {x}", "x": x,
                "y": ys, "series_by": series, "unit": unit, "categories": [_clean(c) for c in cats], "series": data,
                "highlight": highlight or [], "source_query": query_id}
        if chart_type == "waterfall" and res.get("summary"):
            spec["start"] = {"label": "+".join(res["period_a"]) if res["period_a"][0] != res["period_a"][1] else res["period_a"][0],
                             "value": res["summary"]["value_a"]}
            spec["end"] = {"label": res["period_b"][0] if res["period_b"][0] == res["period_b"][1] else "–".join(res["period_b"]),
                           "value": res["summary"]["value_b"]}
        if chart_type == "scatter":
            spec["labels"] = [_clean(r[0]) for r in rows]     # point labels (first column, e.g. the state)
        self.charts[cid] = spec
        return spec


def compact(res: dict, max_rows: int = 60) -> dict:
    """What the model sees: the full result for small results, the head for big ones (the UI still gets everything)."""
    if len(res.get("rows", [])) <= max_rows:
        return res
    out = dict(res)
    out["rows"] = res["rows"][:max_rows]
    out["note"] = (res.get("note", "") + f" Showing the first {max_rows} of {res['row_count']} rows to the model.").strip()
    return out
