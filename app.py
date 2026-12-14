
import json
from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(
    page_title="DigiPlus NOC",
    page_icon="📡",
    layout="wide"
)

HANDOVER_REF = "NOC-7088"

st.title("📡 DigiPlus Network Operations Centre")
st.caption("Night Shift Handover | Network Monitoring Dashboard")


@st.cache_data
def load_data():
    readings = pd.read_csv("output/clean_readings.csv")
    cells = pd.read_csv("data/cells.csv")
    maintenance = pd.read_csv("data/maintenance.csv")

    readings["ts"] = pd.to_datetime(readings["ts"], utc=True)
    readings["ts_ist"] = readings["ts"].dt.tz_convert("Asia/Kolkata")
    readings["date"] = readings["ts_ist"].dt.strftime("%Y-%m-%d")
    readings["traffic_gb"] = readings["traffic_bytes"] / 1_000_000_000

    readings = readings.merge(
        cells[["cell_id", "site_id", "cluster", "vendor", "status"]],
        on="cell_id",
        how="left"
    )

    maintenance["start_ist"] = pd.to_datetime(maintenance["start_ist"])
    maintenance["end_ist"] = pd.to_datetime(maintenance["end_ist"])

    return readings, cells, maintenance


readings, cells, maintenance = load_data()

# Sidebar filters
st.sidebar.header("Dashboard Filters")

clusters = ["All"] + sorted(readings["cluster"].dropna().unique().tolist())
selected_cluster = st.sidebar.selectbox("Select cluster", clusters)

vendors = ["All"] + sorted(readings["vendor"].dropna().unique().tolist())
selected_vendor = st.sidebar.selectbox("Select vendor", vendors)

filtered = readings.copy()

if selected_cluster != "All":
    filtered = filtered[filtered["cluster"] == selected_cluster]

if selected_vendor != "All":
    filtered = filtered[filtered["vendor"] == selected_vendor]

# KPI cards
total_cells = filtered["cell_id"].nunique()
total_traffic = filtered["traffic_gb"].sum()
mean_prb = filtered["prb_percent"].mean()
down_readings = (filtered["avail_sec"] == 0).sum()

c1, c2, c3, c4 = st.columns(4)
c1.metric("Network Cells", f"{total_cells:,}")
c2.metric("Traffic (GB)", f"{total_traffic:,.2f}")
c3.metric("Mean PRB (%)", f"{mean_prb:.2f}")
c4.metric("Down Readings", f"{down_readings:,}")

st.divider()

# Traffic over time
st.subheader("📈 Network Traffic Over Time")

traffic_time = (
    filtered.groupby("ts_ist", as_index=False)["traffic_gb"]
    .sum()
)

fig_traffic = px.line(
    traffic_time,
    x="ts_ist",
    y="traffic_gb",
    labels={
        "ts_ist": "Time (IST)",
        "traffic_gb": "Traffic (GB)"
    }
)

st.plotly_chart(fig_traffic, use_container_width=True)

# Cell availability heatmap
st.subheader("🔥 Cell Availability Heatmap")

heat_data = filtered.copy()
heat_data["interval"] = heat_data["ts_ist"].dt.strftime("%m-%d %H:%M")

heatmap = heat_data.pivot_table(
    index="cell_id",
    columns="interval",
    values="avail_sec",
    aggfunc="first"
)

if not heatmap.empty:
    fig_heat = px.imshow(
        heatmap,
        aspect="auto",
        color_continuous_scale=[
            [0, "red"],
            [0.01, "orange"],
            [1, "green"]
        ],
        labels={
            "x": "Time (IST)",
            "y": "Cell ID",
            "color": "Availability (sec)"
        }
    )
    fig_heat.update_layout(height=700)
    st.plotly_chart(fig_heat, use_container_width=True)
else:
    st.info("No heatmap data available for these filters.")

# Incident detection: 3 consecutive down intervals
st.subheader("🚨 Network Incidents")

incident_rows = filtered[
    filtered["avail_sec"] == 0
].sort_values(["cell_id", "ts"])

cell_incidents = []

for cell_id, group in incident_rows.groupby("cell_id"):
    timestamps = group["ts_ist"].tolist()

    if not timestamps:
        continue

    run = [timestamps[0]]

    for current in timestamps[1:]:
        if current - run[-1] == timedelta(minutes=5):
            run.append(current)
        else:
            if len(run) >= 3:
                cell_incidents.append({
                    "cell_id": cell_id,
                    "start": run[0],
                    "end": run[-1] + timedelta(minutes=5)
                })
            run = [current]

    if len(run) >= 3:
        cell_incidents.append({
            "cell_id": cell_id,
            "start": run[0],
            "end": run[-1] + timedelta(minutes=5)
        })

# Merge overlapping incidents at the same site
site_incidents = []

for incident in cell_incidents:
    site_id = cells.loc[
        cells["cell_id"] == incident["cell_id"], "site_id"
    ].iloc[0]

    incident["site_id"] = site_id

for site_id in cells["site_id"].dropna().unique():
    items = sorted(
        [x for x in cell_incidents if x["site_id"] == site_id],
        key=lambda x: x["start"]
    )

    merged = []

    for item in items:
        if merged and item["start"] < merged[-1]["end"]:
            merged[-1]["end"] = max(
                merged[-1]["end"], item["end"]
            )
            merged[-1]["cells"].add(item["cell_id"])
        else:
            merged.append({
                "site_id": site_id,
                "start": item["start"],
                "end": item["end"],
                "cells": {item["cell_id"]}
            })

    site_incidents.extend(merged)

incident_output = []

for item in site_incidents:
    planned = False

    for _, job in maintenance.iterrows():
        if job["site_id"] != item["site_id"]:
            continue

        if (
            job["start_ist"] <= item["start"].tz_localize(None)
            and item["end"].tz_localize(None) <= job["end_ist"]
        ):
            planned = True
            break

    incident_output.append({
        "site_id": item["site_id"],
        "start": str(item["start"]),
        "end": str(item["end"]),
        "cells": sorted(item["cells"]),
        "type": "Planned" if planned else "Unplanned"
    })

incidents_df = pd.DataFrame(incident_output)

if not incidents_df.empty:
    st.dataframe(incidents_df, use_container_width=True)
    st.metric(
        "Unplanned Incidents",
        int((incidents_df["type"] == "Unplanned").sum())
    )
else:
    st.success("No incidents detected for the selected filters.")

# Sleeping cell detection - same logic as pipeline.py
st.subheader("😴 Sleeping Cell Suspects")

sleeping = []

sleeping_readings = filtered.copy()

dates = sorted(sleeping_readings["date"].unique())

if len(dates) >= 2:
    first_day = sleeping_readings[
        sleeping_readings["date"] == dates[0]
    ]

    second_day = sleeping_readings[
        sleeping_readings["date"] == dates[1]
    ]

    for cell_id, rows in sleeping_readings.groupby("cell_id"):

        day1 = {}
        day2 = {}

        cell_first = first_day[first_day["cell_id"] == cell_id]
        cell_second = second_day[second_day["cell_id"] == cell_id]

        for _, row in cell_first.iterrows():
            ts = row["ts_ist"]
            slot = ts.hour * 12 + ts.minute // 5
            day1[slot] = row

        for _, row in cell_second.iterrows():
            ts = row["ts_ist"]
            slot = ts.hour * 12 + ts.minute // 5
            day2[slot] = row

        zero_streak = 0
        longest_streak = 0
        suspicious = False

        for slot, today in sorted(day2.items()):
            yesterday = day1.get(slot)

            if (
                yesterday is not None
                and yesterday["traffic_bytes"] > 0
                and today["traffic_bytes"] == 0
                and today["avail_sec"] > 0
            ):
                zero_streak += 1
                longest_streak = max(longest_streak, zero_streak)

                if zero_streak >= 6:
                    suspicious = True
            else:
                zero_streak = 0

        if suspicious:
            sleeping.append({
                "cell_id": cell_id,
                "longest_zero_traffic_streak": longest_streak
            })

if sleeping:
    sleeping_df = pd.DataFrame(sleeping)
    st.dataframe(sleeping_df, use_container_width=True)
else:
    st.info("No sleeping-cell suspects found using this comparison.")

# Export JSON
st.subheader("📥 Export Handover Data")

export_data = {
    "handover_ref": HANDOVER_REF,
    "total_cells": int(total_cells),
    "total_traffic_gb": round(float(total_traffic), 2),
    "mean_prb_percent": round(float(mean_prb), 2),
    "incidents": incident_output,
    "sleeping_cell_suspects": sleeping
}

st.download_button(
    "Download Handover JSON",
    data=json.dumps(export_data, indent=4),
    file_name="handover.json",
    mime="application/json"
)

st.caption(f"Handover Reference: {HANDOVER_REF}")
