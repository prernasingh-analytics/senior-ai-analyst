"""
Traceability check: is every number in the answer backed by a query result?

A number counts as traced when it matches, at the precision it is written with, a value in a tool result:
  - directly (12,345 / 0.19), as a percentage (19.0% from 0.1896) or in percentage points;
  - or derived from two values of the same result: a difference (+13.3 pp) or a ratio (3.3x).
Small integers (0-10), years and dates are ignored: they are labels, not findings.
The score is shown under every answer and reported by the evaluation (eval/run_eval.py).
"""
from __future__ import annotations

import itertools
import re

NUM = re.compile(r"(?<![\w.])[-+−]?(?:R\$\s?)?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])[-+−]?(?:R\$\s?)?\d+(?:\.\d+)?")
DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b|\b(?:19|20)\d{2}\b|\b[qQc]\d+\b")


def numbers_in(text: str) -> list[tuple[str, float, int]]:
    text = DATE.sub(" ", text or "")
    out = []
    for m in NUM.finditer(text):
        raw = m.group(0)
        s = raw.replace("R$", "").replace(",", "").replace("−", "-").replace("+", "").strip()
        try:
            v = abs(float(s))
        except ValueError:
            continue
        decimals = len(s.split(".")[1]) if "." in s else 0
        if decimals == 0 and v <= 10:
            continue
        out.append((raw.strip(), v, decimals))
    return out


def _values(result: dict) -> list[list[float]]:
    """Numeric columns of a result (plus its summary) as lists of floats."""
    cols = []
    rows = result.get("rows") or []
    for j in range(len(result.get("columns") or [])):
        col = [float(r[j]) for r in rows if isinstance(r[j], (int, float)) and not isinstance(r[j], bool)]
        if col:
            cols.append(col)
    summ = [float(v) for v in (result.get("summary") or {}).values() if isinstance(v, (int, float))]
    if summ:
        cols.append(summ)
    for s in result.get("series") or []:            # chart specs
        col = [float(v) for v in s.get("data", []) if isinstance(v, (int, float))]
        if col:
            cols.append(col)
    return cols


def _match(x: float, d: int, v: float) -> bool:
    tol = 0.5 * 10 ** (-d) + 1e-9
    v = abs(v)
    return abs(v - x) <= tol or abs(v * 100 - x) <= tol


def check(answer_texts: list[str], results: list[dict]) -> dict:
    direct, pairs = [], []
    for r in results:
        cols = _values(r)
        flat = [v for c in cols for v in c]
        direct.extend(flat)
        for c in cols + [flat[:120]]:
            c = c[:60]
            pairs.extend((a, b) for a, b in itertools.combinations(c, 2))
    found, missing = [], []
    for text in answer_texts:
        for raw, x, d in numbers_in(text):
            if any(_match(x, d, v) for v in direct):
                found.append({"number": raw, "how": "direct"})
            elif any(_match(x, d, a - b) or (b and _match(x, d, a / b)) or (a and _match(x, d, b / a)) for a, b in pairs):
                found.append({"number": raw, "how": "derived"})
            else:
                missing.append(raw)
    total = len(found) + len(missing)
    return {"numbers": total, "traced": len(found), "score": round(len(found) / total, 3) if total else 1.0,
            "untraced": missing}


def answer_texts(answer: dict) -> list[str]:
    texts = [answer.get("headline", "")]
    texts += [f"{k.get('value', '')} {k.get('delta') or ''}" for k in answer.get("kpis", [])]
    texts += [b.get("text") or "" for b in answer.get("blocks", []) if b.get("kind") == "text"]
    texts += [f"{c.get('cause', '')} {c.get('evidence', '')} {c.get('share_of_change') or ''}" for c in answer.get("root_causes", [])]
    return texts
