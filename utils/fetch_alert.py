import ast
from collections import defaultdict
from datetime import timedelta, timezone

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape
from sqlalchemy import text

IST = timezone(timedelta(hours=5, minutes=30))

HAZARD_TABLE_NAME = [
    "hazard_lightning",
    "hazard_rainfall",
    "hazard_coldwave_hotwave",
    "hazard_fog",
]

COLOR_TO_SEVERITY = {1: "low", 2: "moderate", 3: "high", 4: "extreme"}
SEVERITY_RANK = {"low": 1, "moderate": 2, "high": 3, "extreme": 4}


def fetch_alerts(engine, schema, table):
    sql = text(
        f"""
        SELECT indus_circle, district, color, message, toi, vupto, category,update_time
        FROM {schema}.{table}
        WHERE color IN (3,4)
          AND update_time::date = CURRENT_DATE
        ORDER BY indus_circle, color DESC;
        """
    )

    with engine.connect() as conn:
        result = conn.execute(sql)
        rows = result.mappings().all()  # 👈 THIS is the key change
        return rows


# ------------ FETCHING ALL THE HAZARD DATA WITH THE CURRENT DATE
def fetch_all_current_date_hazard(engine, logger):
    logger.info("Fetching current day data from the hazard tables")
    try:

        all_rows = []

        with engine.connect() as conn:
            for table in HAZARD_TABLE_NAME:
                query = text(
                    f"""
                    SELECT * FROM weatherdata.hazard_fog hf 
                    WHERE date::date = '2026-01-17'
                    AND insert_at = (SELECT MAX(insert_at)FROM weatherdata.hazard_fog
                    WHERE date::date = '2026-01-17')
                """
                )
                # query = text(
                #     f"""
                #     SELECT *
                #     FROM weatherdata.{table}
                #     WHERE date::date = CURRENT_DATE
                #     AND insert_at = (
                #         SELECT MAX(insert_at)
                #         FROM weatherdata.{table}
                #         WHERE date::date = CURRENT_DATE
                #     )
                # """
                # )

                df = pd.read_sql_query(query, conn)

                if not df.empty:
                    rows = df.to_dict(orient="records")

                    # Optional: attach source table name
                    for r in rows:
                        r["_source_table"] = table

                    all_rows.extend(rows)

                logger.info(f"Fetched the data from the {table} table")

        # ✅ Group by indus_circle
        grouped = defaultdict(list)

        for row in all_rows:
            circle = row.get("indus_circle")
            grouped[circle].append(row)

        logger.info("Grouped all the data Indus_circle wise.")
        return grouped, all_rows

    except Exception as e:
        print("Error :", e)
        return {}, []


# ---------- INSERTING THE NOW_FORECAST DATA TO THE DATABASE ------------------
def insert_all_features_to_db(features, engine, schema, table_name, logger):

    records = []

    for feature in features:
        row = feature["properties"].copy()
        row["geometry"] = shape(feature["geometry"])
        records.append(row)

    # Create GeoDataFrame
    gdf = gpd.GeoDataFrame(records, geometry="geometry", crs="EPSG:4326")

    # Auto create + append
    gdf.to_postgis(
        name=table_name,
        con=engine,
        schema=schema,
        if_exists="append",  # 👈 appends every time
        index=False,
    )

    logger.info(f"Inserted {len(gdf)} rows into {schema}.{table_name}")


def build_sent_lookup(hazard_report_data):
    lookup = {}

    for circle, entries in hazard_report_data.items():
        for entry in entries:
            severity = entry["severity"].lower()
            districts = [d.strip() for d in entry["district"].split(",")]

            for d in districts:
                lookup[(circle, d.lower())] = severity

    return lookup


def filter_rows(rows, hazard_report_data):

    sent_lookup = build_sent_lookup(hazard_report_data)

    filtered = []

    for row in rows:
        circle = row["indus_circle"]
        district = row["district"].lower()
        new_severity = COLOR_TO_SEVERITY[row["color"]]

        key = (circle, district)

        # If not sent before → keep
        if key not in sent_lookup:
            filtered.append(row)
            continue

        old_severity = sent_lookup[key]

        # Compare priority
        if SEVERITY_RANK[new_severity] > SEVERITY_RANK[old_severity]:
            # New is more severe → keep
            filtered.append(row)
        else:
            # Old is same or worse → drop
            pass

    return filtered
