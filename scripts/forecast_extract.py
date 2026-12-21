"""Build content/forecast/wells.json, the example wells on /forecast, from the BC Energy
Regulator's public production data.

    .venv/bin/python scripts/forecast_extract.py [--cache DIR]

Downloads (about 400 MB in all; kept in --cache so a rerun is quick):
  prod_csv.zip      monthly production per well completion, 1954 to date
  drill_csv.zip     code tables (field areas, formations)
  well_index.csv    well names
and writes two files:
  content/forecast/wells.json   the hand-picked example wells (WELLS below)
  content/forecast/field.json   field groups for the roll-up, type curve and water-oil ratio
                                (FIELDS below)
from https://www.bc-er.ca/data-reports/data-centre/ . Licence: BC Energy Regulator Open Data
Licence (https://bc-er.ca/files/gis/BCER-Open-Data-Licence.pdf), which allows reuse with the
credit line written into the output.

The wells were picked from completions whose first production was in 2012-2019 and that still
produced in 2026: a spread of clean Montney gas and oil declines, two that want b above 1,
and one whose recent production broke away from its decline. Only the primary product's
monthly volume and producing days are kept, with the monthly water volume.

The field group is chosen by rule, not by hand, so it carries no survivor bias from picking
good wells: every completion whose name, map sheet and formation match a FIELDS entry, with true first
production (first month's cumulative equals its volume) in the years given. Wells that stopped
early stay in.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "content" / "forecast" / "wells.json"
FIELD_OUTPUT = ROOT / "content" / "forecast" / "field.json"
BASE = "https://iris.bcogc.ca/download/"
FILES = ("prod_csv.zip", "drill_csv.zip", "well_index.csv")
PRODUCTION_FILES = ("zone_prd_2007_to_2015.csv", "zone_prd_2016_to_2024.csv", "zone_prd_2025_to_present.csv")

# (well authorisation number, completion event, product, note shown on the page)
WELLS = (
    ("32256", "00", "gas", "A clean Montney gas decline: a textbook case for a hyperbolic fit."),
    ("32702", "00", "gas", "A large Montney gas well with b close to 1."),
    ("31048", "00", "gas", "The data want b above 1. Allow b up to 2 and compare the EUR with "
                           "and without a terminal decline."),
    ("35429", "00", "gas", "Steep early decline and a high b: compare the EUR with b held to 1 "
                           "and allowed up to 2."),
    ("32054", "00", "gas", "A Montney gas well in the Northern Montney area."),
    ("33595", "00", "oil", "A Montney oil well with a steady hyperbolic decline."),
    ("33550", "00", "oil", "A Montney oil well with six shut-in months, left out of the fit."),
    ("29483", "00", "oil", "One of the longer oil histories here: production since 2014."),
    ("29395", "00", "gas", "A messy one: production stepped up again late in life. Watch the "
                           "warnings, then move the fit start past the change."),
)
# The field groups, each one operator's development of one formation, chosen by rule.
FIELDS = (
    {
        "id": "swan-lake",
        "name": "Swan Lake Montney gas pads",
        "name_prefix": "MURPHY HZ SWAN",
        "map_sheet": "093-P-09",
        "formation_code": "5000",  # Montney
        "first_years": (2012, 2022),
        "product": "gas",
        "member_note": "One of the Swan Lake field wells.",
        "note": ("Every horizontal Montney gas well on this operator's Swan Lake pads (map sheet "
                 "093-P-09) that started producing from 2012 on: a real development programme, "
                 "drilled pad by pad."),
    },
    {
        "id": "hay-river",
        "name": "Hay River Bluesky heavy oil",
        "name_prefix": "HARVEST HZ HAY",
        "map_sheet": "094-I-09",
        "formation_code": "2600",  # Bluesky
        "first_years": (2012, 2022),
        "product": "oil",
        "member_note": "One of the Hay River Bluesky wells.",
        "note": ("Every horizontal Bluesky heavy-oil well on this operator's Hay River pads (map "
                 "sheet 094-I-09) that started producing from 2012 on, including those that "
                 "have since stopped. Water cut climbs steadily with cumulative oil: the "
                 "textbook case for a water-oil ratio forecast."),
    },
)
PRODUCT_COLUMNS = {"gas": "Gas_prod_vol (e3m3)", "oil": "Oil_prod_vol (m3)"}
CUM_COLUMNS = {"gas": "Gas_prod_cum (e3m3)", "oil": "Oil_prod_cum (m3)"}
WATER_COLUMN = "Water_prod_vol (m3)"
UNITS = {"gas": "e3m3", "oil": "m3"}

SOURCE = {
    "name": "BC Energy Regulator, production data",
    "url": "https://www.bc-er.ca/data-reports/data-centre/",
    "licence": "BC Energy Regulator Open Data Licence",
    "licence_url": "https://bc-er.ca/files/gis/BCER-Open-Data-Licence.pdf",
    "credit": "Contains information licenced under the BC Energy Regulator Open Data Licence.",
}


def fetch(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        target = cache / name
        if target.exists():
            continue
        print(f"downloading {name} ...", file=sys.stderr)
        request = urllib.request.Request(BASE + name, headers={"User-Agent": "bizqlab-forecast-extract"})
        with urllib.request.urlopen(request, timeout=600) as response, open(target, "wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)


def read_csv(lines) -> list[dict]:
    """BC-ER files start with a title line ("ZONE_PRD... FILE") before the header."""
    reader = csv.reader(lines)
    next(reader)
    header = [h.strip() for h in next(reader)]
    return [dict(zip(header, (v.strip() for v in row))) for row in reader if row]


def zip_csv(path: Path, member: str) -> list[dict]:
    with zipfile.ZipFile(path) as archive, archive.open(member) as raw:
        return read_csv(io.TextIOWrapper(raw, encoding="latin-1"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "bcer-cache")
    args = parser.parse_args()
    fetch(args.cache)

    names = well_names(args.cache)
    # (map sheet, name prefix) -> the field it belongs to, by WA number.
    field_of = {}
    for spec in FIELDS:
        for wa, name in names.items():
            if name.startswith(spec["name_prefix"]) and spec["map_sheet"] in name:
                field_of[wa] = spec
    wanted = {(wa, event): (product, note) for wa, event, product, note in WELLS}
    history: dict[tuple[str, str], list] = {}
    water: dict[tuple[str, str], dict[str, float]] = {}
    first_row: dict[tuple[str, str], dict] = {}
    for member in PRODUCTION_FILES:
        for row in zip_csv(args.cache / "prod_csv.zip", member):
            key = (row["Wa_num"], row["Compltn_event_seq"])
            spec = field_of.get(key[0])
            if key in wanted:
                product = wanted[key][0]
            elif spec and row["Formtn_code"] == spec["formation_code"]:
                product = spec["product"]
            else:
                continue
            period = row["Prod_period"]
            month = f"{period[:4]}-{period[4:]}"
            history.setdefault(key, []).append(
                [month, float(row[PRODUCT_COLUMNS[product]] or 0), float(row["Prod_days"] or 0)])
            water.setdefault(key, {})[month] = float(row[WATER_COLUMN] or 0)
            first_row.setdefault(key, row)

    codes = zip_csv(args.cache / "drill_csv.zip", "codes.csv")
    formations = {c["Code"]: c["Description"] for c in codes if c["Table ID"] == "FORT"}
    areas = {a["Area Code"]: a["Area Desc"] for a in zip_csv(args.cache / "drill_csv.zip", "area.csv")}

    def record(wa: str, event: str, product: str, note: str) -> dict:
        key = (wa, event)
        rows = sorted(history.get(key, []))
        if not rows:
            raise SystemExit(f"well {wa}/{event} not found in the production files")
        first = first_row[key]
        return {
            "id": f"{wa}-{event}",
            "name": names.get(wa, f"WA {wa}"),
            "uwi": first["UWI"],
            "field": areas.get(first["Area_code"], first["Area_code"]).title(),
            "formation": formations.get(first["Formtn_code"], first["Formtn_code"]).title(),
            "product": product,
            "unit": UNITS[product],
            "note": note,
            "months": rows,  # [YYYY-MM, volume in the month, producing days]
            "water": [water[key][r[0]] for r in rows],  # m3 of water in each of those months
        }

    wells = [record(wa, event, product, note) for wa, event, product, note in WELLS]
    write(OUTPUT, {"source": SOURCE, "extracted_through": max(w["months"][-1][0] for w in wells),
                   "wells": wells})

    # The field groups: true first production inside the years (the first month's cumulative
    # equals its volume, so the file holds the well's whole life).
    fields, members = [], {}
    for spec in FIELDS:
        lo, hi = spec["first_years"]
        product = spec["product"]
        chosen = []
        for (wa, event), row in sorted(first_row.items()):
            if field_of.get(wa) is not spec or row["Formtn_code"] != spec["formation_code"]:
                continue
            if (wa, event) in wanted and wanted[(wa, event)][0] != product:
                continue
            first_volume = float(row[PRODUCT_COLUMNS[product]] or 0)
            first_cum = float(row[CUM_COLUMNS[product]] or 0)
            if not lo <= int(row["Prod_period"][:4]) <= hi or abs(first_cum - first_volume) > 1:
                continue  # started before the window, or the file does not hold its first month
            chosen.append(record(wa, event, product, spec["member_note"]))
        chosen.sort(key=lambda w: (w["months"][0][0], w["id"]))
        field = {k: spec[k] for k in ("id", "name", "map_sheet", "product", "note")}
        field["formation"] = chosen[0]["formation"] if chosen else ""
        field["area"] = chosen[0]["field"] if chosen else ""
        field["wells"] = [w["id"] for w in chosen]
        fields.append(field)
        for w in chosen:
            members[w["id"]] = w
    write(FIELD_OUTPUT, {"source": SOURCE,
                         "extracted_through": max(w["months"][-1][0] for w in members.values()),
                         "fields": fields, "wells": list(members.values())})


def well_names(cache: Path) -> dict[str, str]:
    with open(cache / "well_index.csv", encoding="latin-1", newline="") as handle:
        reader = csv.reader(handle)
        header = [h.strip() for h in next(reader)]
        names = {}
        for row in reader:
            names.setdefault(row[header.index("WA")].strip(), " ".join(row[header.index("Well Name")].split()))
    return names


def write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}: {len(payload['wells'])} wells", file=sys.stderr)


if __name__ == "__main__":
    main()
