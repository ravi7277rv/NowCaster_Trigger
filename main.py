import ast
import json
import re
from datetime import datetime

import pandas as pd
import requests
from sqlalchemy import text

from utils.db import get_cris_engine, get_weather_engine, update_trigger_status
from utils.fetch_alert import (
    fetch_alerts,
    fetch_all_current_date_hazard,
    filter_rows,
    insert_all_features_to_db,
)
from utils.helper import exec_on_both
from utils.insert_now_cast import insert_nowcast
from utils.logger import setup_logger
from utils.send_mail import build_html, send_mail, send_no_alert_mail

# Table and Schema
SCHEMA = "weatherdata"
TABLE = "realtime_hazard_district"
NOW_FORECAST_TABLE = "now_forecast_table"

# SQL
CREATE_SCHEMA_SQL = f"CREATE SCHEMA IF NOT EXISTS {SCHEMA};"
CREATE_POSTGIS_SQL = "CREATE EXTENSION IF NOT EXISTS postgis;"

CREATE_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS {SCHEMA}.{TABLE} (
    fid TEXT PRIMARY KEY,
    date DATE,
    message TEXT,
    toi INTEGER,
    vupto INTEGER,
    color INTEGER,
    update_time TIMESTAMP,
    district TEXT,
    indus_circle TEXT,
    geom GEOMETRY(MultiPolygon,4326)
);
"""

INSERT_SQL = f"""
INSERT INTO {SCHEMA}.{TABLE}
(fid, date, message, toi, vupto, color, update_time,category, geom)
VALUES (:id,:date,:message,:toi,:vupto,:color,:created_at,:category,
ST_Multi(ST_GeomFromText(:geometry, 4326))
)
ON CONFLICT (fid) DO NOTHING;
"""

UPDATE_SPATIAL_SQL = f"""
UPDATE {SCHEMA}.{TABLE} n
SET district = p.district,
    indus_circle = p.indus_circle
FROM {SCHEMA}.district_geometry_point p
WHERE ST_Contains(n.geom, p.geom);
"""

DELETE_NO_CIRCLE_SQL = f"""
DELETE FROM {SCHEMA}.{TABLE}
WHERE indus_circle IS NULL;
"""

# WFS CONFIG
WFS_URL = f"""https://reactjs.imd.gov.in/geoserver/imd/wfs?service=WFS&version=1.0.0&request=GetFeature&typeName=imd:NowcastWarningDistrict&outputFormat=application/json&srsName=EPSG:4326"""

# Setting UP logger
logger = setup_logger()


def fetch_alerts_from_json(path="now_cast.json"):
    with open(path, "r", encoding="utf-8") as f:
        raw_rows = json.load(f)

    rows = []

    for r in raw_rows:
        if isinstance(r, dict):
            rows.append(r)
            continue

        if isinstance(r, str):
            # Convert datetime.datetime(YYYY,MM,DD,hh,mm,ss) → "YYYY-MM-DD hh:mm:ss"
            def repl(match):
                parts = match.group(1)
                nums = [int(x.strip()) for x in parts.split(",")]
                dt = datetime(*nums)
                return f'"{dt.isoformat()}"'

            r = re.sub(r"datetime\.datetime\((.*?)\)", repl, r)

            rows.append(ast.literal_eval(r))

    return rows


def fetch_kpi_severity_control():
    engine = get_weather_engine()

    sql = text(
        """
        SELECT *
        FROM weatherdata.weather_kpi_controls
    """
    )

    with engine.connect() as conn:
        df = pd.read_sql_query(sql, conn)

    if df.empty:
        return {}

    data = df.to_dict(orient="records")

    # Find India row
    india_row = None
    for row in data:
        if row.get("circle") == "India":
            india_row = row
            break

    if not india_row:
        return {}

    mapping = {}

    # For every key in row, pick extreme_* and high_*
    for key, value in india_row.items():
        if not value:
            continue

        if key.startswith("severity_extreme_"):
            mapping[value] = 4
        elif key.startswith("severity_high_"):
            mapping[value] = 3

    return mapping


# Main function
def main():
    try:
        severity_color = fetch_kpi_severity_control()
        grouped, all_rows = fetch_all_current_date_hazard(get_weather_engine(), logger)
        # with open("grouped_hazard_data.json", "w", encoding="utf-8") as f:
        #     json.dump(grouped, f, indent=2, ensure_ascii=False, default=str)
        logger.info("Fetching IMD Nowcast...")
        # resp = requests.get(WFS_URL, timeout=60)
        # resp.raise_for_status()
        # features = resp.json().get("features", [])
        # insert_all_features_to_db(
        #     features, get_cris_engine(), SCHEMA, NOW_FORECAST_TABLE, logger
        # )
    except Exception as e:
        update_trigger_status("aws", "FAILED")
        update_trigger_status("org", "FAILED")
        logger.info(f"Failed to fetch IMD Nowcast: {e}")
        return

    logger.info("Preparing DB...")
    exec_on_both(CREATE_SCHEMA_SQL, logger)
    exec_on_both(CREATE_POSTGIS_SQL, logger)
    exec_on_both(CREATE_TABLE_SQL, logger)

    logger.info("Inserting alerts...")
    # insert_nowcast(features, get_weather_engine(), INSERT_SQL, logger)
    # insert_nowcast(features, get_cris_engine(), INSERT_SQL, logger)

    logger.info("Spatial tagging...")
    # exec_on_both(UPDATE_SPATIAL_SQL, logger)
    # exec_on_both(DELETE_NO_CIRCLE_SQL, logger)

    logger.info("Evaluating alert trigger...")
    rows = fetch_alerts_from_json()
    # rows = fetch_alerts(get_weather_engine(), SCHEMA, TABLE)
    # with open("now_cast.json", "w", encoding="utf-8") as f:
    #     json.dump(rows, f, indent=2, ensure_ascii=False, default=str)

    if rows:
        rows = filter_rows(rows, grouped)
        html = build_html(rows, severity_color)
        logger.info("Sending mail......")
        send_mail(html, logger)
        logger.info("Email sent successfully")

    else:
        # Optional: send "No Severe Weather" mail
        logger.info("Sending no alert mail...")
        send_no_alert_mail(logger)
        logger.info("No severe weather alerts – informational mail sent")


if __name__ == "__main__":
    try:
        update_trigger_status("aws", "RUNNING")
        update_trigger_status("org", "RUNNING")
        logger.info("Nowforecast process has been started")
        main()
        logger.info("Nowforecast process has been ended")
        update_trigger_status("aws", "SUCCESS")
        update_trigger_status("org", "SUCCESS")
    except Exception as e:
        update_trigger_status("aws", "FAILED")
        update_trigger_status("org", "FAILED")
