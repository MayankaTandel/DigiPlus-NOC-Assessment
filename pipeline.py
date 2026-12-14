
import csv
import sqlite3
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
from multiprocessing import Pool, cpu_count

# ---------------- CONFIGURATION ----------------

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
KPI_FILE = DATA / "kpi_5min.csv"
LATE_FILE = DATA / "kpi_late.csv"
CELLS_FILE = DATA / "cells.csv"
MAINTENANCE_FILE = DATA / "maintenance.csv"

OUTPUT = BASE / "output"
OUTPUT.mkdir(exist_ok=True)

DB_FILE = OUTPUT / "network.db"
CLEAN_FILE = OUTPUT / "clean_readings.csv"

HANDOVER_REF = "NOC-7088"


# ---------------- DATABASE SETUP ----------------

def create_database():
    conn = sqlite3.connect(DB_FILE)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS readings (
            cell_id TEXT,
            ts TEXT,
            ingest_seq INTEGER,
            dl_bytes_total INTEGER,
            prb_util REAL,
            rrc_conn INTEGER,
            drop_calls INTEGER,
            call_attempts INTEGER,
            avail_sec INTEGER,
            PRIMARY KEY (cell_id, ts)
        )
    """)

    conn.commit()
    return conn


# ---------------- STREAM CSV ----------------

def upsert_csv(csv_path, label):
    """Stream one CSV into SQLite; highest ingest_seq wins per cell/timestamp."""
    conn = create_database()
    inserted = 0

    with open(csv_path, "r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)

        for row in reader:
            conn.execute("""
                INSERT INTO readings
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cell_id, ts)
                DO UPDATE SET
                    ingest_seq = excluded.ingest_seq,
                    dl_bytes_total = excluded.dl_bytes_total,
                    prb_util = excluded.prb_util,
                    rrc_conn = excluded.rrc_conn,
                    drop_calls = excluded.drop_calls,
                    call_attempts = excluded.call_attempts,
                    avail_sec = excluded.avail_sec
                WHERE excluded.ingest_seq > readings.ingest_seq
            """, (
                row["cell_id"],
                row["ts"],
                int(row["ingest_seq"]),
                int(row["dl_bytes_total"]),
                float(row["prb_util"]) if row["prb_util"] else None,
                int(row["rrc_conn"]),
                int(row["drop_calls"]),
                int(row["call_attempts"]),
                int(row["avail_sec"])
            ))

            inserted += 1
            if inserted % 5000 == 0:
                conn.commit()

    conn.commit()
    clean_count = conn.execute(
        "SELECT COUNT(*) FROM readings"
    ).fetchone()[0]
    conn.close()

    print(label, "rows:", inserted)
    print("Clean readings in database:", clean_count)
    return inserted, clean_count


def stream_csv():
    return upsert_csv(KPI_FILE, "Original")


def stream_late_csv():
    if not LATE_FILE.exists():
        print("No late CSV found; skipping late-row ingestion.")
        conn = sqlite3.connect(DB_FILE)
        clean_count = conn.execute(
            "SELECT COUNT(*) FROM readings"
        ).fetchone()[0]
        conn.close()
        return 0, clean_count

    return upsert_csv(LATE_FILE, "Late")


# ---------------- WORKER PROCESS ----------------

def process_cell(cell_id):
    conn = sqlite3.connect(DB_FILE)

    rows = conn.execute("""
        SELECT ts, dl_bytes_total, prb_util,
               avail_sec, ingest_seq
        FROM readings
        WHERE cell_id = ?
        ORDER BY ts
    """, (cell_id,)).fetchall()

    conn.close()

    results = []
    previous_counter = None

    for ts, counter, prb, avail, seq in rows:

        # First reading counts as zero
        if previous_counter is None:
            traffic = 0

        # Counter reset
        elif counter < previous_counter:
            traffic = counter

        # Normal traffic
        else:
            traffic = counter - previous_counter

        previous_counter = counter

        results.append({
            "cell_id": cell_id,
            "ts": ts,
            "traffic": traffic,
            "prb": prb,
            "avail": avail,
            "ingest_seq": seq
        })

    return results


# ---------------- LOAD CELL INFORMATION ----------------

def load_cells():
    cells = {}

    with open(CELLS_FILE, newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            cells[row["cell_id"]] = row

    return cells


# ---------------- LOAD MAINTENANCE WINDOWS ----------------

def load_maintenance():
    windows = {}

    with open(MAINTENANCE_FILE, newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):

            start = datetime.strptime(
                row["start_ist"], "%Y-%m-%d %H:%M"
            ).replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))

            end = datetime.strptime(
                row["end_ist"], "%Y-%m-%d %H:%M"
            ).replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))

            start = start.astimezone(timezone.utc)
            end = end.astimezone(timezone.utc)

            windows.setdefault(row["site_id"], []).append(
                (start, end)
            )

    return windows


# ---------------- INCIDENT DETECTION ----------------

def find_incidents(results, cells, maintenance):

    cell_incidents = []

    for cell_id, rows in results.items():

        down_times = []

        for row in rows:
            if row["avail"] == 0:
                down_times.append(
                    datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
                )
            else:
                down_times.append(None)

        current = []

        for ts in down_times:
            if ts is not None:
                current.append(ts)
            else:
                if len(current) >= 3:
                    cell_incidents.append({
                        "site": cells[cell_id]["site_id"],
                        "cell": cell_id,
                        "start": current[0],
                        "end": current[-1] + timedelta(minutes=5)
                    })
                current = []

        if len(current) >= 3:
            cell_incidents.append({
                "site": cells[cell_id]["site_id"],
                "cell": cell_id,
                "start": current[0],
                "end": current[-1] + timedelta(minutes=5)
            })

    # Merge overlapping incidents at the same site
    by_site = {}

    for incident in cell_incidents:
        by_site.setdefault(incident["site"], []).append(incident)

    merged = []

    for site, incidents in by_site.items():

        incidents.sort(key=lambda x: x["start"])

        for incident in incidents:

            if merged and merged[-1]["site"] == site and incident["start"] < merged[-1]["end"]:
                merged[-1]["end"] = max(
                    merged[-1]["end"], incident["end"]
                )
                merged[-1]["cells"].add(incident["cell"])

            else:
                merged.append({
                    "site": site,
                    "start": incident["start"],
                    "end": incident["end"],
                    "cells": {incident["cell"]}
                })

    planned = 0
    unplanned = 0

    for incident in merged:

        windows = maintenance.get(incident["site"], [])

        is_planned = any(
            incident["start"] >= start and incident["end"] <= end
            for start, end in windows
        )

        incident["type"] = "Planned" if is_planned else "Unplanned"

        if is_planned:
            planned += 1
        else:
            unplanned += 1

    return merged, planned, unplanned


# ---------------- MAIN PIPELINE ----------------

def run_pipeline(workers=4):

    print("\nStarting DigiPlus NOC pipeline...")
    print("Workers:", workers)

    # Reuse the existing database instead of rereading the full original feed.
    conn = create_database()
    existing_count = conn.execute(
        "SELECT COUNT(*) FROM readings"
    ).fetchone()[0]
    conn.close()

    if existing_count == 0:
        original, clean = stream_csv()
    else:
        print("Existing readings found:", existing_count)
        print("Skipping original KPI feed to avoid rereading it.")
        original, clean = 0, existing_count

    # The change request explicitly supplies these late rows; ingest them
    # even though they arrived more than two hours after their intervals.
    late_count, clean = stream_late_csv()

    conn = sqlite3.connect(DB_FILE)

    cell_ids = [
        row[0] for row in conn.execute(
            "SELECT DISTINCT cell_id FROM readings"
        )
    ]

    conn.close()

    cells = load_cells()
    maintenance = load_maintenance()

    results = {}

    with Pool(processes=workers) as pool:

        for cell_rows in pool.imap_unordered(
            process_cell, cell_ids
        ):
            if cell_rows:
                results[cell_rows[0]["cell_id"]] = cell_rows

    # Calculate traffic and PRB
    total_bytes = 0
    prb_values = []

    with open(CLEAN_FILE, "w", newline="", encoding="utf-8") as file:

        writer = csv.writer(file)

        writer.writerow([
            "cell_id", "ts", "traffic_bytes",
            "prb_percent", "avail_sec"
        ])

        for cell_id, rows in results.items():

            vendor = cells[cell_id]["vendor"]

            for row in rows:

                total_bytes += row["traffic"]

                prb = row["prb"]

                if prb is not None:

                    # Actual data: CHARLIE sends ratio;
                    # ALPHA and BRAVO send percentages.
                    if vendor == "CHARLIE":
                        prb = prb * 100

                    prb_values.append(prb)

                writer.writerow([
                    cell_id,
                    row["ts"],
                    row["traffic"],
                    prb,
                    row["avail"]
                ])

    # Detect incidents
    incidents, planned, unplanned = find_incidents(
        results, cells, maintenance
    )

    # Sleeping cell candidates:
    # Day 1 had traffic in a time slot, but day 2
    # has zero traffic while the cell remains available.
    sleeping = []

    for cell_id, rows in results.items():

        day1 = {}
        day2 = {}

        for row in rows:
            ts = datetime.fromisoformat(
                row["ts"].replace("Z", "+00:00")
            )

            slot = ts.hour * 12 + ts.minute // 5

            if ts.day == 7:
                day1[slot] = row

            elif ts.day == 8:
                day2[slot] = row

        zero_streak = 0
        suspicious = False

        for slot, today in sorted(day2.items()):

            yesterday = day1.get(slot)

            if (
                yesterday
                and yesterday["traffic"] > 0
                and today["traffic"] == 0
                and today["avail"] > 0
            ):
                zero_streak += 1

                if zero_streak >= 6:
                    suspicious = True
            else:
                zero_streak = 0

        if suspicious:
            sleeping.append(cell_id)

    mean_prb = (
        sum(prb_values) / len(prb_values)
        if prb_values else 0
    )

    print("\n========== RESULTS ==========")
    print("Clean readings:", clean)
    print("Total traffic GB:", round(total_bytes / 1e9, 2))
    print("Planned incidents:", planned)
    print("Unplanned incidents:", unplanned)
    print("Mean PRB:", round(mean_prb, 2))
    print("Sleeping cells:", sleeping)

    return {
        "handover_ref": HANDOVER_REF,
        "clean_readings": clean,
        "total_traffic_gb": round(total_bytes / 1e9, 2),
        "planned_incidents": planned,
        "unplanned_incidents": unplanned,
        "mean_prb": round(mean_prb, 2),
        "sleeping_cells": sleeping
    }


if __name__ == "__main__":

    import time

    start = time.perf_counter()

    result = run_pipeline(workers=4)

    elapsed = time.perf_counter() - start

    print("\nExecution time:", round(elapsed, 2), "seconds")
    print("Rows per second:", round(
        result["clean_readings"] / elapsed, 2
    ))
