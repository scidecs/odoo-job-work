# -*- coding: utf-8 -*-
"""GST helpers. Sources are listed in README.md."""
import re
from datetime import date

GST_START = date(2017, 7, 1)
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}$")
# Rule 55(1): serial number of at most sixteen characters; the ITC-04 tool allows letters, digits, "/" and "-".
CHALLAN_NO_RE = re.compile(r"^[A-Za-z0-9/-]{1,16}$")

# Odoo state code -> (GST state code, name)
STATES = {
    "JK": "01", "HP": "02", "PB": "03", "CH": "04", "UK": "05", "UT": "05", "HR": "06", "DL": "07", "RJ": "08",
    "UP": "09", "BR": "10", "SK": "11", "AR": "12", "NL": "13", "MN": "14", "MZ": "15", "TR": "16", "ML": "17",
    "AS": "18", "WB": "19", "JH": "20", "OR": "21", "OD": "21", "CG": "22", "CT": "22", "MP": "23", "GJ": "24",
    "DD": "25", "DN": "26", "MH": "27", "KA": "29", "GA": "30", "LD": "31", "KL": "32", "TN": "33", "PY": "34",
    "AN": "35", "TS": "36", "TG": "36", "AP": "37", "LA": "38",
}

# UQC used when the unit has none of its own: (code, description), by Odoo's own unit records.
UNIT_UQC = {
    "uom.product_uom_unit": "UNT-UNITS",
    "uom.product_uom_dozen": "DOZ-DOZENS",
    "uom.product_uom_kgm": "KGS-KILOGRAMS",
    "uom.product_uom_gram": "GMS-GRAMMES",
    "uom.product_uom_ton": "TON-TONNES",
    "uom.product_uom_meter": "MTR-METERS",
    "uom.product_uom_cm": "CMS-CENTIMETERS",
    "uom.uom_square_meter": "SQM-SQUARE METERS",
    "uom.product_uom_litre": "LTR-LITRES",
    "uom.product_uom_cubic_meter": "CBM-CUBIC METERS",
}


def fy_start(day):
    """First day of the Indian financial year containing ``day``."""
    return date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def fy_label(day, long=False):
    start = fy_start(day).year
    return ("%d-%02d" % (start, (start + 1) % 100)) if long else "%02d-%02d" % (start % 100, (start + 1) % 100)


def clean_gstin(value):
    return re.sub(r"\s", "", value or "").upper()


def valid_gstin(value):
    return bool(GSTIN_RE.match(value or ""))


def state_code(state):
    """Two-digit GST code of a ``res.country.state``; empty when unknown."""
    if not state or state.country_id.code != "IN":
        return ""
    return STATES.get(state.code or "", "")


def state_label(state):
    code = state_code(state)
    return "%s-%s" % (code, state.name) if code else ""


def tool_text(value, limit):
    """Text the ITC-04 tool accepts: letters, digits, space, "/" and "-", cut to ``limit``."""
    text = re.sub(r"[^A-Za-z0-9/\- ]+", " ", value or "")
    return re.sub(r"\s+", " ", text).strip()[:limit].strip()
