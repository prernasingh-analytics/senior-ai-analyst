"""
Generate the Senior AI Analyst Power BI Project (PBIP) as plain-text files, and export its data.

    python powerbi/build_pbip.py        (run from the senior-ai-analyst folder, after src/build_warehouse.py)

Output (open SeniorAIAnalyst.pbip in Power BI Desktop, then set the DataFolder parameter to powerbi_data\\):
    powerbi_data/*.csv                       star schema exported from the warehouse (not in git: regenerate it)
    powerbi/SeniorAIAnalyst.SemanticModel/   4 tables, 3 relationships, DAX measures (TMDL)
    powerbi/SeniorAIAnalyst.Report/          3 pages in PBIR: Delivery Health, Root Cause, Customer Impact

The DAX measures implement the SAME governed metrics as src/metrics.yaml (the agent's definitions):
the build fails if a metric is missing, so the dashboard and the AI can never disagree on what "late rate" means.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import uuid
from pathlib import Path

import sqlite3

import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = "SeniorAIAnalyst"
SM = HERE / f"{NAME}.SemanticModel"
RP = HERE / f"{NAME}.Report"
DATA = ROOT / "powerbi_data"
DEFAULT_FOLDER = "C:\\SeniorAIAnalyst\\powerbi_data\\"

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric"
V_REPORT, V_PAGE, V_VISUAL = "3.0.0", "2.0.0", "2.4.0"


def tag(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "senior-ai-analyst/" + "/".join(parts)))


def q(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else "'" + name.replace("'", "''") + "'"


# ============================================================================
# DATA EXPORT
# ============================================================================
STATES = {  # code: (name, region)
    "AC": ("Acre", "North"), "AL": ("Alagoas", "Northeast"), "AP": ("Amapá", "North"), "AM": ("Amazonas", "North"),
    "BA": ("Bahia", "Northeast"), "CE": ("Ceará", "Northeast"), "DF": ("Distrito Federal", "Center-West"),
    "ES": ("Espírito Santo", "Southeast"), "GO": ("Goiás", "Center-West"), "MA": ("Maranhão", "Northeast"),
    "MT": ("Mato Grosso", "Center-West"), "MS": ("Mato Grosso do Sul", "Center-West"), "MG": ("Minas Gerais", "Southeast"),
    "PA": ("Pará", "North"), "PB": ("Paraíba", "Northeast"), "PR": ("Paraná", "South"), "PE": ("Pernambuco", "Northeast"),
    "PI": ("Piauí", "Northeast"), "RJ": ("Rio de Janeiro", "Southeast"), "RN": ("Rio Grande do Norte", "Northeast"),
    "RS": ("Rio Grande do Sul", "South"), "RO": ("Rondônia", "North"), "RR": ("Roraima", "North"),
    "SC": ("Santa Catarina", "South"), "SP": ("São Paulo", "Southeast"), "SE": ("Sergipe", "Northeast"), "TO": ("Tocantins", "North"),
}


def export_data():
    DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(f"file:{ROOT / 'data' / 'warehouse.db'}?mode=ro", uri=True)
    # integer surrogate keys keep the file small (the 32-character ids would triple it)
    pd.read_sql("""
        SELECT row_number() OVER (ORDER BY purchase_ts, order_id) AS order_key,
               dense_rank() OVER (ORDER BY customer_unique_id) AS customer_key,
               customer_state, order_status, purchase_date,
               is_delivered, is_late, days_late,
               round(delivery_days, 2) AS delivery_days, round(promise_days, 2) AS promise_days,
               round(seller_handover_days, 2) AS seller_handover_days, round(carrier_days, 2) AS carrier_days,
               round(items_value, 2) AS items_value, round(freight_value, 2) AS freight_value,
               round(payment_value, 2) AS payment_value, payment_type, review_score,
               is_first_order, customer_returned, coalesce(main_category, 'no items') AS main_category,
               s.seller_key, round(distance_km) AS distance_km,
               CASE WHEN is_delivered = 0 THEN 'Not delivered' WHEN is_late = 1 THEN 'Late' ELSE 'On time' END AS delivery_outcome,
               CASE WHEN is_delivered = 0 THEN NULL WHEN days_late <= -15 THEN '15+ days early' WHEN days_late <= -8 THEN '8-14 days early'
                    WHEN days_late <= -1 THEN '1-7 days early' WHEN days_late = 0 THEN 'On the day' WHEN days_late <= 3 THEN '1-3 days late'
                    WHEN days_late <= 7 THEN '4-7 days late' WHEN days_late <= 14 THEN '8-14 days late' ELSE '15+ days late' END AS delivery_bucket,
               CASE WHEN is_delivered = 0 THEN NULL WHEN days_late <= -15 THEN 1 WHEN days_late <= -8 THEN 2 WHEN days_late <= -1 THEN 3
                    WHEN days_late = 0 THEN 4 WHEN days_late <= 3 THEN 5 WHEN days_late <= 7 THEN 6 WHEN days_late <= 14 THEN 7 ELSE 8 END AS bucket_order
        FROM fact_orders f
        LEFT JOIN (SELECT seller_id, row_number() OVER (ORDER BY seller_id) AS seller_key FROM dim_sellers) s
               ON s.seller_id = f.main_seller_id
        ORDER BY order_key""", con).convert_dtypes().astype({"distance_km": "Float64"}) \
        .to_csv(DATA / "fact_orders.csv", index=False)
    pd.read_sql("""SELECT row_number() OVER (ORDER BY seller_id) AS seller_key, state AS seller_state, city AS seller_city
        FROM dim_sellers ORDER BY 1""", con).to_csv(DATA / "dim_sellers.csv", index=False)
    d = pd.date_range("2016-09-01", "2018-10-31", freq="D")
    pd.DataFrame({"date": d.strftime("%Y-%m-%d"), "month": d.strftime("%Y-%m"), "year": d.year,
                  "week_start": (d - pd.to_timedelta(d.weekday, unit="D")).strftime("%Y-%m-%d"),
                  "weekday": d.strftime("%a"), "weekday_no": d.isocalendar().day.values}) \
        .to_csv(DATA / "dim_date.csv", index=False)
    (DATA / "dim_state.csv").write_text("state,state_name,region\n" +
                                        "".join(f"{k},{n},{r}\n" for k, (n, r) in sorted(STATES.items())))
    print("exported", ", ".join(f"{p.name} ({p.stat().st_size / 1e6:.1f} MB)" for p in sorted(DATA.glob("*.csv"))))


# ============================================================================
# SEMANTIC MODEL
# ============================================================================
T, I, D = ("string", "type text", None), ("int64", "Int64.Type", "#,0"), ("double", "type number", None)
DT = ("dateTime", "type date", "yyyy-mm-dd")

TABLES: dict[str, dict] = {
    "fact_orders": {"file": "fact_orders.csv", "cols": {
        "order_key": I, "customer_key": I, "customer_state": T, "order_status": T, "purchase_date": DT,
        "is_delivered": I, "is_late": I, "days_late": I, "delivery_days": D, "promise_days": D,
        "seller_handover_days": D, "carrier_days": D, "items_value": D, "freight_value": D, "payment_value": D,
        "payment_type": T, "review_score": I, "is_first_order": I, "customer_returned": I, "main_category": T,
        "seller_key": I, "distance_km": D, "delivery_outcome": T, "delivery_bucket": T, "bucket_order": I}},
    "dim_date": {"file": "dim_date.csv", "date_table": True, "cols": {
        "date": DT, "month": T, "year": I, "week_start": DT, "weekday": T, "weekday_no": I}},
    "dim_state": {"file": "dim_state.csv", "cols": {"state": T, "state_name": T, "region": T}},
    "dim_sellers": {"file": "dim_sellers.csv", "cols": {"seller_key": I, "seller_state": T, "seller_city": T}},
}
PERCENT_COLS: set = set()
SORT_BY = {("fact_orders", "delivery_bucket"): "bucket_order", ("dim_date", "weekday"): "weekday_no"}
NO_SUMMARIZE = {"order_key", "customer_key", "seller_key", "is_delivered", "is_late", "days_late", "review_score",
                "is_first_order", "customer_returned", "bucket_order", "year", "weekday_no", "delivery_days",
                "promise_days", "seller_handover_days", "carrier_days", "distance_km"}

F = "fact_orders"
OK_STATUS = f'NOT {F}[order_status] IN {{ "canceled", "unavailable" }}'
# metric key in src/metrics.yaml -> (measure name, DAX, format)
GOVERNED = {
    "late_rate": ("Late Rate", f"CALCULATE ( AVERAGE ( {F}[is_late] ), {F}[is_delivered] = 1 )", "0.0%"),
    "orders": ("Orders", f"COUNTROWS ( {F} )", "#,0"),
    "delivered_orders": ("Delivered Orders", f"CALCULATE ( COUNTROWS ( {F} ), {F}[is_delivered] = 1 )", "#,0"),
    "gmv": ("GMV", f"CALCULATE ( SUM ( {F}[items_value] ), {OK_STATUS} )", "R$ #,0"),
    "aov": ("Average Order Value", f"CALCULATE ( AVERAGE ( {F}[payment_value] ), {OK_STATUS} )", "R$ #,0.00"),
    "avg_review": ("Avg Review", f"AVERAGE ( {F}[review_score] )", "0.00"),
    "low_review_rate": ("Low Review Rate",
                        f"DIVIDE (\n    CALCULATE ( COUNTROWS ( {F} ), {F}[review_score] IN {{ 1, 2 }} ),\n"
                        f"    CALCULATE ( COUNTROWS ( {F} ), NOT ISBLANK ( {F}[review_score] ) )\n)", "0.0%"),
    "delivery_days": ("Delivery Days", f"CALCULATE ( AVERAGE ( {F}[delivery_days] ), {F}[is_delivered] = 1 )", "0.0"),
    "promise_days": ("Promise Days", f"CALCULATE ( AVERAGE ( {F}[promise_days] ), {F}[is_delivered] = 1 )", "0.0"),
    "seller_handover_days": ("Seller Handover Days",
                             f"CALCULATE ( AVERAGE ( {F}[seller_handover_days] ), {F}[is_delivered] = 1 )", "0.0"),
    "carrier_days": ("Carrier Days", f"CALCULATE ( AVERAGE ( {F}[carrier_days] ), {F}[is_delivered] = 1 )", "0.0"),
    "repeat_rate": ("Repeat Rate", f"CALCULATE ( AVERAGE ( {F}[customer_returned] ), {F}[is_first_order] = 1 )", "0.0%"),
    "cancel_rate": ("Cancel Rate",
                    f"DIVIDE (\n    CALCULATE ( COUNTROWS ( {F} ), {F}[order_status] IN {{ \"canceled\", \"unavailable\" }} ),\n"
                    f"    COUNTROWS ( {F} )\n)", "0.0%"),
    "freight_share": ("Freight Share",
                      f"CALCULATE (\n    DIVIDE ( SUM ( {F}[freight_value] ), SUM ( {F}[items_value] ) ),\n"
                      f"    {F}[is_delivered] = 1,\n    {F}[items_value] > 0\n)", "0.0%"),
}
_metrics = yaml.safe_load((ROOT / "src" / "metrics.yaml").read_text())
_missing = set(_metrics) ^ set(GOVERNED)
if _missing:
    sys.exit(f"metrics.yaml and the DAX measures disagree: {sorted(_missing)}")

MEASURES = [(F, name, dax, fmt, "Governed metrics") for name, dax, fmt in GOVERNED.values()] + [
    (F, "Late Rate Prev Month", "CALCULATE ( [Late Rate], DATEADD ( dim_date[date], -1, MONTH ) )", "0.0%", "Analysis"),
    (F, "Late Rate MoM (pp)", "( [Late Rate] - [Late Rate Prev Month] ) * 100", "+0.0;-0.0;0.0", "Analysis"),
    (F, "Buffer Days", "[Promise Days] - [Delivery Days]", "0.0", "Analysis"),
    (F, "Late Orders", f"CALCULATE ( COUNTROWS ( {F} ), {F}[is_late] = 1 )", "#,0", "Analysis"),
    (F, "Customers", f"DISTINCTCOUNT ( {F}[customer_key] )", "#,0", "Analysis"),
]
# (from table, from column, to table, to column, both directions)
RELATIONSHIPS = [
    (F, "purchase_date", "dim_date", "date", False),
    (F, "customer_state", "dim_state", "state", False),
    (F, "seller_key", "dim_sellers", "seller_key", False),
]


def m_partition(table: str, spec: dict) -> str:
    types = ", ".join(f'{{"{c}", {t[1]}}}' for c, t in spec["cols"].items())
    lines = [
        "let",
        f'    Source = Csv.Document(File.Contents(DataFolder & "{spec["file"]}"), '
        "[Delimiter = \",\", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),",
        "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
        f'    Typed = Table.TransformColumnTypes(Promoted, {{{types}}}, "en-US")',
        "in",
        "    Typed",
    ]
    return "\n".join("\t\t\t\t" + l for l in lines)


def table_tmdl(name: str, spec: dict) -> str:
    out = [f"table {q(name)}", f"\tlineageTag: {tag('table', name)}"]
    if spec.get("date_table"):
        out.append("\tdataCategory: Time")
    out.append("")
    for tname, mname, dax, fmt, folder in MEASURES:
        if tname != name:
            continue
        if "\n" in dax:
            out.append(f"\tmeasure {q(mname)} =")
            out += ["\t\t\t" + l for l in dax.split("\n")]
        else:
            out.append(f"\tmeasure {q(mname)} = {dax}")
        out.append(f"\t\tformatString: {fmt}")
        if folder:
            out.append(f"\t\tdisplayFolder: {folder}")
        out += [f"\t\tlineageTag: {tag('measure', name, mname)}", ""]
    for col, (dtype, _, fmt) in spec["cols"].items():
        out.append(f"\tcolumn {q(col)}")
        out.append(f"\t\tdataType: {dtype}")
        if spec.get("date_table") and col == "date":
            out.append("\t\tisKey")
        if col in PERCENT_COLS:
            out.append("\t\tformatString: 0.0%")
        elif fmt:
            out.append(f"\t\tformatString: {fmt}")
        out.append(f"\t\tlineageTag: {tag('column', name, col)}")
        numeric = dtype in ("int64", "double")
        out.append(f"\t\tsummarizeBy: {'sum' if numeric and col not in NO_SUMMARIZE else 'none'}")
        out.append(f"\t\tsourceColumn: {col}")
        if (name, col) in SORT_BY:
            out.append(f"\t\tsortByColumn: {SORT_BY[(name, col)]}")
        if dtype == "dateTime":
            out += ["", "\t\tannotation UnderlyingDateTimeDataType = Date"]
        out.append("")
    out += [f"\tpartition {q(name)} = m", "\t\tmode: import", "\t\tsource =", m_partition(name, spec), "",
            "\tannotation PBI_ResultType = Table", ""]
    return "\n".join(out)





def build_semantic_model():
    d = SM / "definition"
    (d / "tables").mkdir(parents=True)
    write_json(SM / "definition.pbism", {
        "$schema": f"{SCHEMA}/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.0", "settings": {}})
    (d / "database.tmdl").write_text("database\n\tcompatibilityLevel: 1567\n\n")
    order = json.dumps(["DataFolder", *TABLES])
    model = ["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
             "\tsourceQueryCulture: en-US", "\tdataAccessOptions", "\t\tlegacyRedirects",
             "\t\treturnErrorValuesAsNull", "",
             f"annotation PBI_QueryOrder = {order}", "",
             "annotation __PBI_TimeIntelligenceEnabled = 0", ""]
    model += [f"ref table {q(t)}" for t in TABLES] + [""]
    (d / "model.tmdl").write_text("\n".join(model))
    (d / "expressions.tmdl").write_text(
        f'expression DataFolder = "{DEFAULT_FOLDER}" meta [IsParameterQuery = true, Type = "Text", '
        f'IsParameterQueryRequired = true]\n\tlineageTag: {tag("expression", "DataFolder")}\n\n'
        "\tannotation PBI_ResultType = Text\n\n")
    rels = []
    for f_t, f_c, t_t, t_c, both in RELATIONSHIPS:
        rels.append(f"relationship {tag('rel', f_t, f_c, t_t, t_c)}")
        if both:
            rels.append("\tcrossFilteringBehavior: bothDirections")
        rels += [f"\tfromColumn: {q(f_t)}.{q(f_c)}", f"\ttoColumn: {q(t_t)}.{q(t_c)}", ""]
    (d / "relationships.tmdl").write_text("\n".join(rels))
    for name, spec in TABLES.items():
        (d / "tables" / f"{name}.tmdl").write_text(table_tmdl(name, spec))


# ============================================================================
# REPORT (PBIR)
# ============================================================================
INK, INK2, ACCENT = "#0B0B0B", "#52514E", "#2A78D6"


def lit(v) -> dict:
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, (int, float)):
        s = f"{v}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def color(hex_: str) -> dict:
    return {"solid": {"color": lit(hex_)}}


def col(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def meas(entity: str, prop: str) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def proj(field: dict, display: str | None = None) -> dict:
    kind = "Column" if "Column" in field else "Measure"
    ent, prop = field[kind]["Expression"]["SourceRef"]["Entity"], field[kind]["Property"]
    p = {"field": field, "queryRef": f"{ent}.{prop}", "nativeQueryRef": prop}
    if display:
        p["displayName"] = display
    return p


class Page:
    def __init__(self, name: str, display: str):
        self.name, self.display, self.visuals = name, display, []

    def add(self, vid: str, x, y, w, h, visual: dict):
        self.visuals.append({
            "$schema": f"{SCHEMA}/item/report/definition/visualContainer/{V_VISUAL}/schema.json",
            "name": vid,
            "position": {"x": x, "y": y, "z": len(self.visuals) * 1000, "height": h, "width": w,
                         "tabOrder": len(self.visuals) * 1000},
            "visual": visual,
        })


def container(title: str | None, subtitle: str | None = None) -> dict:
    o = {"background": [{"properties": {"show": lit(True), "color": color("#FFFFFF")}}],
         "border": [{"properties": {"show": lit(True), "color": color("#E5E4DF"), "radius": lit(6)}}],
         "padding": [{"properties": {"top": lit(8), "bottom": lit(8), "left": lit(10), "right": lit(10)}}]}
    if title:
        o["title"] = [{"properties": {"show": lit(True), "text": lit(title), "fontColor": color(INK),
                                      "fontSize": lit(12), "bold": lit(True)}}]
    else:
        o["title"] = [{"properties": {"show": lit(False)}}]
    if subtitle:
        o["subTitle"] = [{"properties": {"show": lit(True), "text": lit(subtitle), "fontColor": color(INK2),
                                         "fontSize": lit(9)}}]
    return o


def textbox(text: str, size: int = 20, bold: bool = True, ink: str = INK, sub: str | None = None) -> dict:
    paras = [{"textRuns": [{"value": text, "textStyle": {"fontWeight": "bold" if bold else "normal",
                                                          "fontSize": f"{size}pt", "color": ink}}]}]
    if sub:
        paras.append({"textRuns": [{"value": sub, "textStyle": {"fontSize": "10pt", "color": INK2}}]})
    return {"visualType": "textbox",
            "objects": {"general": [{"properties": {"paragraphs": paras}}]},
            "visualContainerObjects": {"background": [{"properties": {"show": lit(False)}}],
                                       "border": [{"properties": {"show": lit(False)}}]}}


def card(field: dict, label: str) -> dict:
    return {"visualType": "card",
            "query": {"queryState": {"Values": {"projections": [proj(field, label)]}}},
            "objects": {"labels": [{"properties": {"fontSize": lit(26), "color": color(INK)}}],
                        "categoryLabels": [{"properties": {"show": lit(True), "fontSize": lit(10),
                                                           "color": color(INK2)}}]},
            "visualContainerObjects": container(None)}


def slicer(field: dict, title: str) -> dict:
    return {"visualType": "slicer",
            "query": {"queryState": {"Values": {"projections": [proj(field)]}}},
            "objects": {"data": [{"properties": {"mode": lit("Dropdown")}}],
                        "header": [{"properties": {"show": lit(True), "text": lit(title), "fontColor": color(INK2)}}]},
            "visualContainerObjects": {"title": [{"properties": {"show": lit(False)}}],
                                       "background": [{"properties": {"show": lit(False)}}]}}


def bar(category: dict, value: dict, title: str, sub: str | None = None, desc: bool = True,
        color_hex: str = ACCENT, value_label: str | None = None) -> dict:
    return {"visualType": "clusteredBarChart",
            "query": {"queryState": {"Category": {"projections": [proj(category)]},
                                     "Y": {"projections": [proj(value, value_label)]}},
                      "sortDefinition": {"sort": [{"field": value, "direction": "Descending" if desc else "Ascending"}],
                                         "isDefaultSort": False}},
            "objects": {"dataPoint": [{"properties": {"fill": color(color_hex)}}],
                        "labels": [{"properties": {"show": lit(True), "color": color(INK2)}}],
                        "valueAxis": [{"properties": {"show": lit(False)}}],
                        "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}]},
            "visualContainerObjects": container(title, sub)}


def line(category: dict, values: list[tuple[dict, str]], title: str, sub: str | None = None,
         series: dict | None = None) -> dict:
    qs = {"Category": {"projections": [proj(category)]},
          "Y": {"projections": [proj(v, label) for v, label in values]}}
    if series:
        qs["Series"] = {"projections": [proj(series)]}
    return {"visualType": "lineChart",
            "query": {"queryState": qs},
            "objects": {"lineStyles": [{"properties": {"strokeWidth": lit(2)}}],
                        "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                        "valueAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                        "legend": [{"properties": {"show": lit(len(values) > 1 or series is not None),
                                                   "position": lit("Top")}}]},
            "visualContainerObjects": container(title, sub)}


def table(fields: list[tuple[dict, str]], title: str, sub: str | None = None,
          sort: dict | None = None) -> dict:
    v = {"visualType": "tableEx",
         "query": {"queryState": {"Values": {"projections": [proj(f, label) for f, label in fields]}}},
         "objects": {"columnHeaders": [{"properties": {"bold": lit(True), "fontColor": color(INK)}}],
                     "values": [{"properties": {"wordWrap": lit(True)}}]},
         "visualContainerObjects": container(title, sub)}
    if sort:
        v["query"]["sortDefinition"] = {"sort": [{"field": sort, "direction": "Descending"}], "isDefaultSort": False}
    return v


def matrix(rows: dict, cols: dict, value: dict, title: str, sub: str | None = None) -> dict:
    return {"visualType": "pivotTable",
            "query": {"queryState": {"Rows": {"projections": [proj(rows)]},
                                     "Columns": {"projections": [proj(cols)]},
                                     "Values": {"projections": [proj(value)]}}},
            "objects": {"columnHeaders": [{"properties": {"bold": lit(True)}}],
                        "subTotals": [{"properties": {"rowSubtotals": lit(False), "columnSubtotals": lit(False)}}]},
            "visualContainerObjects": container(title, sub)}



def column(category: dict, values: list[tuple[dict, str]], title: str, sub: str | None = None,
           series: dict | None = None, stacked: bool = False, labels: bool = True) -> dict:
    """Vertical columns: several measures side by side, or one measure split by a series column."""
    qs = {"Category": {"projections": [proj(category)]},
          "Y": {"projections": [proj(v, lab) for v, lab in values]}}
    if series:
        qs["Series"] = {"projections": [proj(series)]}
    return {"visualType": "columnChart" if stacked else "clusteredColumnChart",
            "query": {"queryState": qs},
            "objects": {"labels": [{"properties": {"show": lit(labels), "color": color(INK2)}}],
                        "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                        "valueAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                        "legend": [{"properties": {"show": lit(len(values) > 1 or series is not None),
                                                   "position": lit("Top")}}]},
            "visualContainerObjects": container(title, sub)}


def single_slicer(field: dict, title: str) -> dict:
    s = slicer(field, title)
    s["objects"]["selection"] = [{"properties": {"singleSelect": lit(True), "strictSingleSelect": lit(True)}}]
    return s


FOOT = "Olist Brazilian e-commerce, Sep 2016 - Oct 2018. Measures = the governed metrics the AI agent uses (src/metrics.yaml)."
DD, ST = "dim_date", "dim_state"


def build_pages() -> list[Page]:
    p1 = Page("health", "1 · Delivery Health")
    p1.add("h_title", 16, 8, 960, 56, textbox("Late deliveries: 6.8% overall, 19.0% at the March 2018 peak", 20, sub=FOOT))
    p1.add("h_region", 992, 8, 272, 56, slicer(col(ST, "region"), "Customer region"))
    for i, (m, lab) in enumerate([("Orders", "Orders"), ("Late Rate", "Late delivery rate"),
                                  ("Delivery Days", "Avg days to deliver"), ("Avg Review", "Avg review score")]):
        p1.add(f"h_kpi{i}", 16 + i * 312, 72, 300, 92, card(meas(F, m), lab))
    p1.add("h_late", 16, 176, 828, 260, line(col(DD, "month"), [(meas(F, "Late Rate"), "Late rate")],
                                             "Late delivery rate by purchase month", "Spikes: Nov 2017 (Black Friday) and Feb-Mar 2018"))
    p1.add("h_state", 860, 176, 404, 528, bar(col(ST, "state"), meas(F, "Late Rate"), "Late rate by customer state",
                                              "North-east and RJ worst; far northern states are rarely late", value_label="Late rate"))
    p1.add("h_orders", 16, 448, 828, 256, column(col(DD, "month"), [(meas(F, "Orders"), "Orders")],
                                                 "Orders by purchase month", "Volume grew fast through 2017", labels=False))

    p2 = Page("rootcause", "2 · Root Cause")
    p2.add("r_title", 16, 8, 960, 56, textbox("Why: carriers slowed while promises got shorter", 20, sub=FOOT))
    p2.add("r_month", 992, 8, 272, 56, slicer(col(DD, "month"), "Purchase month"))
    p2.add("r_stages", 16, 72, 828, 300, line(
        col(DD, "month"), [(meas(F, "Carrier Days"), "Carrier transit"), (meas(F, "Promise Days"), "Promised time"),
                           (meas(F, "Seller Handover Days"), "Seller hand-over")],
        "The delivery journey by month (days)", "Seller hand-over stays flat; carrier transit and the promise move"))
    p2.add("r_mom", 860, 72, 404, 300, column(col(DD, "month"), [(meas(F, "Late Rate MoM (pp)"), "pp vs previous month")],
                                              "Late rate change vs previous month (pp)", "Which months broke the trend", labels=False))
    p2.add("r_states", 16, 384, 828, 320, table(
        [(col(ST, "state"), "State"), (meas(F, "Late Rate"), "Late rate"), (meas(F, "Delivery Days"), "Days to deliver"),
         (meas(F, "Promise Days"), "Days promised"), (meas(F, "Buffer Days"), "Buffer"), (meas(F, "Orders"), "Orders")],
        "Promise vs reality by state", "Late rate tracks the buffer, not the distance", sort=meas(F, "Late Rate")))
    p2.add("r_cat", 860, 384, 404, 320, bar(col(F, "main_category"), meas(F, "Late Orders"), "Late orders by category",
                                            "Volume of late orders, not rate", value_label="Late orders"))

    p3 = Page("impact", "3 · Customer Impact")
    p3.add("i_title", 16, 8, 1248, 56, textbox("A late order costs about 2 stars and fewer repeat customers", 20, sub=FOOT))
    for i, (m, lab) in enumerate([("Avg Review", "Avg review score"), ("Low Review Rate", "Reviews with 1-2 stars"),
                                  ("Repeat Rate", "Customers who order again"), ("Customers", "Customers (real people)")]):
        p3.add(f"i_kpi{i}", 16 + i * 312, 72, 300, 92, card(meas(F, m), lab))
    p3.add("i_bucket", 16, 176, 620, 260, column(col(F, "delivery_bucket"), [(meas(F, "Avg Review"), "Avg review")],
                                                 "Review score by delivery timing", "Early barely matters; late drops the score"))
    p3.add("i_low", 652, 176, 612, 260, column(col(F, "delivery_bucket"), [(meas(F, "Low Review Rate"), "1-2 star share")],
                                               "Share of 1-2 star reviews by delivery timing", "From about 9% to about 80%"))
    p3.add("i_repeat", 16, 448, 404, 256, column(col(F, "delivery_outcome"), [(meas(F, "Repeat Rate"), "Repeat rate")],
                                                 "Repeat purchase after the first order", "First order late vs on time"))
    p3.add("i_trend", 436, 448, 828, 256, line(col(DD, "month"), [(meas(F, "Avg Review"), "Avg review")],
                                               "Average review by purchase month", "Dips mirror the late-delivery spikes"))
    return [p1, p2, p3]


def build_report():
    d = RP / "definition"
    (d / "pages").mkdir(parents=True)
    write_json(RP / "definition.pbir", {
        "$schema": f"{SCHEMA}/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0", "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}})
    write_json(d / "version.json", {
        "$schema": f"{SCHEMA}/item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"})
    theme = "SeniorAIAnalystTheme.json"
    write_json(d / "report.json", {
        "$schema": f"{SCHEMA}/item/report/definition/report/{V_REPORT}/schema.json",
        "themeCollection": {"customTheme": {
            "name": theme, "type": "RegisteredResources",
            "reportVersionAtImport": {"visual": V_VISUAL, "page": V_PAGE, "report": V_REPORT}}},
        "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                              "items": [{"name": theme, "path": theme, "type": "CustomTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True, "defaultDrillFilterOtherVisuals": True}})
    res = RP / "StaticResources" / "RegisteredResources"
    res.mkdir(parents=True)
    write_json(res / theme, {
        "name": "SeniorAIAnalyst",
        "dataColors": ["#2A78D6", "#EB6834", "#1BAF7A", "#EDA100", "#E87BA4", "#008300", "#6250D6", "#E34948"],
        "foreground": INK, "background": "#FFFFFF", "tableAccent": ACCENT,
        "good": "#0CA30C", "neutral": "#EDA100", "bad": "#E34948",
        "visualStyles": {"page": {"*": {"background": [{"color": {"solid": {"color": "#F4F4F2"}},
                                                        "transparency": 0}]}}}})
    pages = build_pages()
    write_json(d / "pages" / "pages.json", {
        "$schema": f"{SCHEMA}/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p.name for p in pages], "activePageName": pages[0].name})
    for p in pages:
        pd_ = d / "pages" / p.name
        write_json(pd_ / "page.json", {
            "$schema": f"{SCHEMA}/item/report/definition/page/{V_PAGE}/schema.json",
            "name": p.name, "displayName": p.display, "displayOption": "FitToPage", "height": 720, "width": 1280})
        for v in p.visuals:
            write_json(pd_ / "visuals" / v["name"] / "visual.json", v)


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def main():
    for p in (SM, RP):
        if p.exists():
            shutil.rmtree(p)
    export_data()
    build_semantic_model()
    build_report()
    write_json(HERE / f"{NAME}.pbip", {
        "$schema": f"{SCHEMA}/pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
        "artifacts": [{"report": {"path": f"{NAME}.Report"}}], "settings": {"enableAutoRecovery": True}})
    (HERE / ".gitignore").write_text("# Power BI Desktop local caches\n**/.pbi/localSettings.json\n**/.pbi/cache.abf\n")
    n = sum(1 for _ in HERE.rglob("*") if _.is_file())
    print(f"PBIP written to {HERE} ({n} files)")


if __name__ == "__main__":
    main()
