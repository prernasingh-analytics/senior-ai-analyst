# Power BI guide: SeniorAIAnalyst.pbip

The report is generated as a **Power BI Project (PBIP)**: plain-text TMDL (model) and PBIR (report) files, so every measure
and visual is reviewable in git and rebuilt by `python powerbi/build_pbip.py`.

## Open it (Windows, Power BI Desktop)

1. Run the pipeline once (`src/build_warehouse.py`, then `powerbi/build_pbip.py`). This writes `powerbi_data/*.csv` (about 15 MB, not in git).
2. Copy the `senior-ai-analyst` folder to `C:\SeniorAIAnalyst\` (or anywhere).
3. Open `powerbi\SeniorAIAnalyst.pbip`. If your folder is different: **Transform data → Edit parameters → DataFolder**, set it to the
   full path of `powerbi_data\` (ending with `\`), then **Refresh**.
4. Save the screenshots for the README into `docs/images/`.

## Model (star schema)

| Table | Rows | Role |
|---|---|---|
| `fact_orders` | 99,441 | One row per order: lateness, journey stages, values, review, repeat flags |
| `dim_date` | 791 | Calendar, marked as the date table (needed for `DATEADD`) |
| `dim_state` | 27 | State name and region (North, Northeast, Center-West, Southeast, South) |
| `dim_sellers` | 3,095 | Seller state and city |

Relationships: `fact_orders[purchase_date] → dim_date[date]`, `fact_orders[customer_state] → dim_state[state]`,
`fact_orders[seller_key] → dim_sellers[seller_key]` (many-to-one, single direction). The 32-character ids are replaced by integer
keys in the export, which makes the file about a third of the size.

## Measures = the governed metrics

The 14 measures in the "Governed metrics" folder implement `src/metrics.yaml`, the same definitions the AI agent uses.
`build_pbip.py` stops with an error if a metric exists in one place and not the other.

| Measure | DAX (shortened) | Why it's written this way |
|---|---|---|
| Late Rate | `CALCULATE(AVERAGE(is_late), is_delivered = 1)` | Lateness only exists for delivered orders |
| Low Review Rate | `DIVIDE(COUNTROWS where review_score IN {1,2}, COUNTROWS where review not blank)` | `BLANK() <= 2` is TRUE in DAX, so `<= 2` would count orders without a review |
| Repeat Rate | `CALCULATE(AVERAGE(customer_returned), is_first_order = 1)` | Per real customer: measured on first orders only |
| Freight Share | `CALCULATE(DIVIDE(SUM(freight), SUM(items)), …)` | A ratio of sums, not an average of ratios |
| Late Rate MoM (pp) | `([Late Rate] - CALCULATE([Late Rate], DATEADD(dim_date[date], -1, MONTH))) * 100` | Time intelligence needs the marked date table |
| Buffer Days | `[Promise Days] - [Delivery Days]` | The driver found in the state investigation |

## Pages

1. **Delivery Health**: KPIs, late rate by month, orders by month, late rate by state, and a region slicer.
2. **Root Cause**: the delivery journey by month (carrier transit, promised time, seller hand-over), month-on-month change, a promise vs reality table by state, and late orders by category.
3. **Customer Impact**: review score and 1-2 star share by delivery timing (sorted early → late), repeat rate after a late vs on-time first order, and the review trend.

## Validation done here

* TMDL deserialised and re-serialised with Microsoft's `TmdlSerializer`: 4 tables, 3 relationships, 19 measures.
* All 33 PBIR JSON files validated against Microsoft's published JSON schemas.
* The DAX was not executed here (no Power BI engine on Linux): check the KPI cards against `docs/evaluation.md` after the first refresh. For example, Late Rate = 6.77% and Orders = 99,441.
