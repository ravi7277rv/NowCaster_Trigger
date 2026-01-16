from collections import defaultdict
from datetime import timedelta, timezone

import pandas as pd
from sqlalchemy import text

IST = timezone(timedelta(hours=5, minutes=30))

HAZARD_TABLE_NAME = [
    "hazard_lightning",
    "hazard_rainfall",
    "hazard_coldwave_hotwave",
    "hazard_fog",
]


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


def get_subject_time(engine, schema, table):
    sql = text(
        f"""
        SELECT MAX(update_time)
        FROM {schema}.{table}
        WHERE color IN (3,4);
    """
    )

    with engine.connect() as conn:
        ts = conn.execute(sql).scalar()

    return ts.astimezone(IST).strftime("%d %b %Y | %H:%M IST") if ts else "N/A"


def fetch_all_current_date_hazard(engine, logger):
    logger.info("Fetching current day data from the hazard tables")
    try:

        all_rows = []

        with engine.connect() as conn:
            for table in HAZARD_TABLE_NAME:
                query = text(
                    f"""
                    SELECT *
                    FROM weatherdata.{table}
                    WHERE date::date = CURRENT_DATE
                """
                )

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
