
import sqlite3
import pandas as pd

conn = sqlite3.connect("output/network.db")

tables = pd.read_sql_query(
    "SELECT name FROM sqlite_master WHERE type='table'",
    conn
)

print("DATABASE TABLES:")
print(tables)

print("\nCELLS DATA:")
print(pd.read_csv("data/cells.csv", nrows=3).to_string())

print("\nMAINTENANCE DATA:")
print(pd.read_csv("data/maintenance.csv", nrows=3).to_string())

conn.close()
