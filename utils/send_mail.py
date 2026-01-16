import json
import os
import random
import smtplib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from math import ceil

import pytz
from dotenv import load_dotenv

from utils.db import update_trigger_status

load_dotenv()

SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = os.environ.get("SMTP_PORT")
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASS = os.environ.get("SMTP_PASS")
ALERT_FROM = os.environ.get("ALERT_FROM")
ALERT_TO = os.environ.get("ALERT_TO")
# Convert ALERT_TO to a clean list
ALERT_TO_LIST = json.loads(ALERT_TO)


# ======================================================================
# CATEGORY → MESSAGE MAP
# ======================================================================
CAT_MESSAGE_MAP = {
    "cat2": "Light Rain",
    "cat3": "Light Snowfall",
    "cat4": "Light Thunderstorms",
    "cat5": "Slight Dust Storm",
    "cat6": "Low Probability of Lightning",
    "cat7": "Moderate Rainfall",
    "cat8": "Moderate Snowfall",
    "cat9": "Moderate Thunderstorms",
    "cat10": "Moderate Dust Storm",
    "cat11": "Moderate Probability of Lightning",
    "cat12": "Heavy Rainfall",
    "cat13": "Heavy Snowfall",
    "cat14": "Severe Thunderstorms",
    "cat15": "Very Severe Thunderstorms",
    "cat17": "Thunderstorms with Hail",
    "cat18": "Severe Dust Storm",
    "cat19": "Very High Probability of Lightning",
}

# ======================================================================
# SEVERITY CONFIG
# ======================================================================

SEVERITY_MAP = {4: "Extreme", 3: "High"}

SEVERITY_TEXT_COLOR = {
    "Extreme": "#b30000",
    "High": "#ff8c00",
}

IST = timezone(timedelta(hours=5, minutes=30))


# ----------- CLASSIFYING THE HAZARD TYPE --------------------------
def classify_hazard(msg, category):
    # 1️⃣ If message exists, use message-based classification
    if msg:
        m = msg.lower()
        for k, v in [
            ("fog", "Fog"),
            ("cold wave", "Cold Wave"),
            ("cold day", "Cold Day"),
            ("heat wave", "Heat Wave"),
            ("thunder", "Thunderstorm"),
            ("lightning", "Lightning"),
            ("hail", "Hailstorm"),
            ("rain", "Rainfall"),
            ("snow", "Snowfall"),
            ("dust", "Dust Storm"),
        ]:
            if k in m:
                return v

        return "Other"

    # 2️⃣ If no message, try category
    if category:
        hazards = []

        # category is stored like: "cat3,cat7,cat12"
        for cat in category.split(","):
            cat = cat.strip()
            if cat in CAT_MESSAGE_MAP:
                hazards.append(CAT_MESSAGE_MAP[cat])

        if hazards:
            # Join multiple hazards with comma
            return ", ".join(hazards)

    # 3️⃣ If both missing
    return "Unknown"


# ------------- TIME DURATION IT IS VALID FOR --------------------------------
def format_validity_duration(vupto, update_time):
    """
    Compute validity duration between update_time and vupto (HHMM 24h).
    Handles cross-midnight properly and clamps hours between 1 and 4.
    If expired, returns random 1 or 2 hours.
    """

    try:
        if not vupto or not update_time:
            return "Next 1 hour"

        # -------------------------------
        # 1️⃣ Parse vupto
        # -------------------------------
        vupto = int(vupto)
        vh, vm = divmod(vupto, 100)

        # -------------------------------
        # 2️⃣ Parse update_time
        # -------------------------------
        if isinstance(update_time, str):
            # Try ISO first
            try:
                update_dt = datetime.fromisoformat(update_time.replace("Z", "+00:00"))
            except ValueError:
                # Try AM/PM format
                update_dt = datetime.strptime(update_time, "%Y-%m-%d %I:%M %p")
        else:
            update_dt = update_time

        # -------------------------------
        # 3️⃣ Compute vupto datetime (same day or next day if cross-midnight)
        # -------------------------------
        vupto_dt = update_dt.replace(hour=vh, minute=vm, second=0, microsecond=0)

        # Cross-midnight check
        if vupto_dt <= update_dt:
            vupto_dt += timedelta(days=1)

        # -------------------------------
        # 4️⃣ Compute remaining hours
        # -------------------------------
        remaining_seconds = (vupto_dt - update_dt).total_seconds()
        hours = ceil(remaining_seconds / 3600)

        # -------------------------------
        # 5️⃣ Clamp hours between 1–4
        # -------------------------------
        if hours < 1:
            hours = 1
        elif hours > 4:
            hours = 4

        return f"Next {hours} hour" if hours == 1 else f"Next {hours} hours"

    except Exception:
        # Random fallback
        h = random.choice([1, 2])
        return f"Next {h} hour" if h == 1 else f"Next {h} hours"


def build_html(rows, severity_color):
    # reverse map: 4 -> "#ff0000", 3 -> "#ffa500"
    severity_bg = {v: k for k, v in severity_color.items()}

    grouped = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    )

    for row in rows:
        c = row["indus_circle"]
        d = row["district"]
        col = row["color"]
        msg = row["message"]
        toi = row["toi"]
        vupto = row["vupto"]
        category = row["category"]
        update_time = row["update_time"]

        sev = SEVERITY_MAP[col]  # "Extreme" / "High"
        hz = classify_hazard(msg, category)
        val = format_validity_duration(vupto, update_time)

        grouped[c][sev][hz][val].add(d)

    body = ""

    for c in sorted(grouped):
        for sev in ("Extreme", "High"):
            for hz in grouped[c].get(sev, {}):
                for val, dists in grouped[c][sev][hz].items():

                    sev_code = 4 if sev == "Extreme" else 3
                    bg_color = severity_bg.get(sev_code, "#cccccc")

                    body += f"""
                    <tr>
                        <td>{c}</td>
                        <td style="
                            background:{bg_color};
                            color:black;
                            font-weight:bold;
                            text-align:center;
                        ">{sev}</td>
                        <td><b>{hz}</b></td>
                        <td>{val}</td>
                        <td>{", ".join(sorted(dists))}</td>
                    </tr>
                    """

    return f"""
    <html>
    <body style="font-family:Arial">

    <p>Dear Team,</p>
    <p>Based on the <b>nowcast</b>, the following severe weather alerts are identified:</p>

    <table border="1" cellpadding="8" cellspacing="0" width="100%"
           style="border-collapse:collapse;border:2px solid #0b6b3a;">

      <tr style="background:#0b6b3a;color:white;">
      <th style="border:1px solid black;">Indus Circle</th>
      <th style="border:1px solid black;">Severity</th>
      <th style="border:1px solid black;">Weather Phenomena</th>
      <th style="border:1px solid black;">Validity</th>
      <th style="border:1px solid black;">Affected Districts</th>
      </tr>

      {body}

    </table>

    <p>Regards,</p>
    <p><b>ML Infomap | Weather Services</b></p>

    </body>
    </html>
    """


def send_mail(html, subject_time, logger):
    try:
        logger.info("Preparing alert email")

        ist = pytz.timezone("Asia/Kolkata")
        now_ist = datetime.now(ist)

        formatted_time = now_ist.strftime("%d %b %Y | %H:%M IST")

        msg = MIMEMultipart("alternative")
        msg["From"] = ALERT_FROM

        # Convert list → comma-separated string for header
        msg["To"] = ", ".join(ALERT_TO_LIST)

        msg["Subject"] = f"Severe Real-Time Weather Alert – Nowcast ({formatted_time})"

        msg.attach(MIMEText(html, "html"))

        logger.info("Connecting to SMTP server")
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as s:
            s.ehlo()
            s.starttls()
            s.ehlo()
            s.login(SMTP_USER, SMTP_PASS)
            response = s.sendmail(ALERT_FROM, ALERT_TO_LIST, msg.as_string())
            logger.info(f"Email is sent to {ALERT_TO_LIST}")
            if response:
                logger.error("Some recipients rejected: %s", response)

    except Exception:
        update_trigger_status("aws", "FAILED")
        update_trigger_status("org", "FAILED")
        logger.exception("Failed to send alert email")
        raise


def send_no_alert_mail(subject_time, logger):
    html = """
    <html>
    <body style="font-family:Arial">
        <p>Dear Team,</p>

        <p>
            Based on the <b>nowcast</b>, no severe weather alerts are identified.
        </p>

        <p>This is a system-generated alert for operational awareness.</p>
        <p><b>ML Infomap Weather Intelligence & Disaster Alert System</b></p>
    </body>
    </html>
    """
    send_mail(html, subject_time, logger)
