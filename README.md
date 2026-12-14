Receipt: DGP1.eyJ2IjoxLCJyIjoiMjMyMTY3IiwibiI6Ik1heWFua2EgTWFoZW5kcmEgVGFuZGVsIiwicyI6MTc5NzIyNzQyNjg5OSwiYSI6eyJhMSI6IjI3MjQ0NCIsImEyIjoiNjIwOTIuODkiLCJhMyI6IjIxIiwiYTQiOiI0Mi4wNSIsImE1IjoiTUg2MjE2LTMsIE1IOTQzOS0yLCBNSDg4NDYtMywgTUgzMjgzLTEsIE1IOTI4NS0yLCBNSDkyODUtMSIsImE2IjoiNjIwOTYuMDkiLCJhNyI6IjE5In0sInQiOnsiYTEiOls5OTg1MzIsOTk4NTMyXSwiYTIiOlsxMDE2NzM5LDEwMTY3MzldLCJhMyI6WzEwMjc4MzIsMTAyNzgzMl0sImE0IjpbMTA0MTE5NiwxMDQxMTk2XSwiYTUiOlsxMDU4OTQ3LDEwNTg5NDddLCJhNiI6WzQ4NTk5NjUsNDg1OTk2NV0sImE3IjpbNDg3MzQ3Niw0ODczNDc2XX0sImNyIjo0MTk5NzIxLCJnIjo1MDk3MjA3fQ.13ap51v

# DigiPlus NOC – Night Shift Handover

## 1. Project Overview

DigiPlus NOC is a network monitoring and analytics pipeline that processes 5-minute mobile network KPI readings for 480 cells over a 48-hour period.

The system cleans duplicate readings, processes late-arriving records, calculates traffic volumes, detects network incidents, identifies sleeping-cell suspects, and displays network information through an interactive Streamlit dashboard.

## 2. Features

- CSV-based KPI processing.
- Row-by-row CSV ingestion using SQLite.
- Multiprocessing with configurable worker count.
- Duplicate handling using the highest `ingest_seq` for each cell and timestamp.
- Late-arriving KPI record processing.
- Traffic calculation from running counters, including counter resets.
- Incident detection using 3 consecutive down intervals.
- Planned and unplanned incident classification using maintenance windows.
- PRB utilization normalization.
- Sleeping-cell suspect identification.
- Interactive Streamlit dashboard with KPIs and heatmap.
- JSON output containing the required `handover_ref: NOC-7088`.

## 3. Project Structure

```text
DigiPlus-NOC/
├── data/
│   ├── cells.csv
│   ├── kpi_5min.csv
│   ├── kpi_late.csv
│   └── maintenance.csv
├── output/
│   ├── clean_readings.csv
│   └── network.db
├── app.py
├── benchmark.py
├── check_data.py
├── pipeline.py
└── README.md
```

## 4. Requirements

- Python 3
- SQLite
- pandas
- Streamlit
- Plotly

Install dependencies:

```bash
pip install pandas streamlit plotly
```

## 5. How to Run

Run the pipeline:

```bash
python pipeline.py
```

Run the benchmark:

```bash
python benchmark.py
```

Launch the dashboard:

```bash
streamlit run app.py
```

## 6. Data Processing Rules

- One reading per cell per interval is retained, selecting the highest `ingest_seq`.
- Late rows are integrated and duplicate resolution is applied again.
- Traffic volume is calculated from the difference between consecutive running counters.
- If the counter decreases, the current counter value is treated as traffic after a reset.
- The first reading for a cell has zero traffic.
- A cell is considered down only when `avail_sec == 0`.
- An incident requires 3 consecutive down intervals.
- Overlapping incidents at the same site are merged.
- Incidents fully inside a maintenance window are classified as planned; others are unplanned.
- Missing PRB values are excluded from the mean.

## 7. Data Dictionary Correction

Inspection of the actual dataset showed that CHARLIE provides PRB utilization as a ratio between 0 and 1, which must be multiplied by 100.

ALPHA and BRAVO provide PRB utilization as percentages and are retained without conversion.

This correction is applied during preprocessing.

## 8. Initial Benchmark Results

The following benchmark was performed before the change request, using 272,444 clean readings.

| Workers | Execution Time | Throughput |
|---|---:|---:|
| 1 | 4.90 seconds | 55,577.99 rows/sec |
| 4 | 4.05 seconds | 67,230.36 rows/sec |

The 4-worker configuration achieved higher throughput than the 1-worker configuration.

## 9. Initial Processing Results

- Original rows: 278,005
- Clean readings: 272,444
- Duplicates removed: 5,561
- Total traffic: 62,092.89 GB
- Planned incidents: 8
- Unplanned incidents: 21
- Mean PRB utilization: 42.05%

## 10. Change Request Implementation

Two changes were applied:

1. **Late KPI records:** Integrated 102 additional records from `kpi_late.csv`. The existing SQLite database was reused, avoiding a complete reread of the original KPI feed. The highest `ingest_seq` rule was applied again.
2. **Updated incident rule:** Changed incident detection from 2 consecutive down intervals to 3 consecutive down intervals.

After applying these changes, traffic and incident results were recalculated.

### Final Change Request Results

| Metric | Final Result |
|---|---:|
| Existing clean readings | 272,444 |
| Late rows received | 102 |
| Final clean readings | 272,513 |
| Total traffic | 62,096.09 GB |
| Planned incidents | 8 |
| Unplanned incidents | 19 |
| Mean PRB utilization | 42.05% |
| Execution time | 2.28 seconds |
| Throughput | 119,756.28 rows/sec |

## 11. Final Assessment Answers

| Question | Answer |
|---|---|
| A1 – Clean readings before change | 272444 |
| A2 – Initial total traffic (GB) | 62092.89 |
| A3 – Initial unplanned incidents | 21 |
| A4 – Mean PRB utilization (%) | 42.05 |
| A5 – Sleeping-cell suspects | MH6216-3, MH9439-2, MH8846-3, MH3283-1, MH9285-2, MH9285-1 |
| A6 – Total traffic after change (GB) | 62096.09 |
| A7 – Unplanned incidents after change | 19 |

## 12. Limitations

The implementation focuses on KPI processing, data cleaning, incident detection, sleeping-cell analysis, multiprocessing, and dashboard visualization. Functionality not implemented in the submitted code is outside the current scope.

## 13. Handover Reference

NOC-7088