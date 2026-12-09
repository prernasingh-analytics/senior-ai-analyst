# Findings: what the investigations found

Every number below comes from the recorded demo investigations (`site/replays.js`), which run through the MCP server on the
real data and pass the traceability check. Re-run with `python scripts/record_replays.py`.

## 1. The March 2018 spike was carriers plus shorter promises, not the order mix

* The late rate rose from **5.7% in January to 19.0% in March 2018** (+13.3 pp). February was 14.1%. In April it was back to 4.5%.
* **Mix vs rate by customer state:** the mix effect was -0.1% of the change. The rise happened *inside* every large state; product categories tell the same story.
* **Mechanism:** seller hand-over stayed flat (3.2 → 3.0 days), but carrier transit grew from 10.5 to 13.0 days, while the promised delivery time shrank from 26.3 to 22.0 days.
* **Impact:** in March, RJ reached 34.5% late; the average review fell from 4.04 to 3.75 stars.
* **Caveat:** carriers are not named in the data, so "carriers slowed" is measured from timestamps.

## 2. Black Friday 2017 overloaded the carriers

* **1,176 orders on 24 November 2017**, against a median of 205 a day in November to mid-December.
* For orders placed in Black Friday week, carrier transit averaged **12.4 days, up from 8.5** two weeks earlier; seller hand-over barely moved. The late rate was 4.2% in October and 12.4% in November.
* Again a rate effect: every category got worse, and the category mix explains almost nothing.
* **Recommendation:** lengthen delivery promises for peak weeks.

## 3. Late delivery costs stars and repeat customers

* Late orders average **2.27 stars vs 4.29** on time; 62.4% of late orders get 1-2 stars vs 9.3%.
* Being early barely matters (4.2-4.3 stars). Being just 1-3 days late drops the score to 3.29.
* Customers whose **first order was late come back 2.5%** of the time vs 3.1% (real customers, `customer_unique_id`). This is an association with a small base, so treat it as direction.

## 4. Lateness is about the promise, not the distance

* AL has the highest late rate (21.4%); RJ is 12.1% late on 12,350 orders.
* Across states, the late rate correlates **-0.71 with the buffer** (promised minus actual days) and only **0.32 with distance**. Far northern states are rarely late because their promises are long.
* **Lever:** recalibrate promised delivery dates by state, starting with RJ and the north-east.
