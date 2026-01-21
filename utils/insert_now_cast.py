import json
from datetime import datetime, timezone

from shapely.geometry import shape
from sqlalchemy import text

from utils.helper import build_message, clean_int


def build_category_from_props(p):
    active = []

    for i in range(2, 19):  # 👈 IGNORE cat1
        try:
            v = p.get(f"cat{i}")

            # Skip null / empty
            if v is None or v == "":
                continue

            # If it's a string → accept it
            if isinstance(v, str):
                active.append(f"cat{i}")
                continue

            # If it's number → accept if > 0
            if int(v) > 0:
                active.append(f"cat{i}")

        except:
            pass

    if not active:
        return None

    return ",".join(active)


def empty_to_none(x):
    if x is None:
        return None
    if isinstance(x, str) and x.strip() == "":
        return None
    return x


def insert_nowcast(features, engine, INSERT_SQL, logger):
    logger.info(f"Insertion to the table for engine{engine} started")
    rows = []
    with engine.begin() as conn:
        for f in features:
            p = f["properties"]

            color = clean_int(p.get("Color"))
            if color not in (3, 4):
                continue

            category_value = build_category_from_props(p)

            s = p.get("update_time")  # "2026-01-16T09:57:54Z"

            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))

            # Force UTC and REMOVE timezone info (make it naive UTC)
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)

            message = p.get("message") or build_message(p)

            conn.execute(
                text(INSERT_SQL),
                {
                    "id": f["id"],
                    "date": p.get("Date"),
                    "message": message,
                    "toi": clean_int(p.get("toi")),
                    "vupto": clean_int(p.get("vupto")),
                    "color": color,
                    "created_at": dt,
                    "category": empty_to_none(category_value),
                    "geometry": shape(f["geometry"]).wkt,
                },
            )
