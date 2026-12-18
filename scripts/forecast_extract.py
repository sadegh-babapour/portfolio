"""Build content/forecast/wells.json, the example wells on /forecast, from the BC Energy
Regulator's public production data.

    .venv/bin/python scripts/forecast_extract.py [--cache DIR]

Downloads (about 400 MB in all; kept in --cache so a rerun is quick):
  prod_csv.zip      monthly production per well completion, 1954 to date
  drill_csv.zip     code tables (field areas, formations)
  well_index.csv    well names
from https://www.bc-er.ca/data-reports/data-centre/ . Licence: BC Energy Regulator Open Data
Licence (https://bc-er.ca/files/gis/BCER-Open-Data-Licence.pdf), which allows reuse with the
credit line written into the output.

The wells were picked from completions whose first production was in 2012-2019 and that still
produced in 2026: a spread of clean Montney gas and oil declines, two that want b above 1,
and one whose recent production broke away from its decline. Only the primary product's
monthly volume and producing days are kept.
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
PRODUCT_COLUMNS = {"gas": "Gas_prod_vol (e3m3)", "oil": "Oil_prod_vol (m3)"}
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

    wanted = {(wa, event): (product, note) for wa, event, product, note in WELLS}
    history: dict[tuple[str, str], list] = {key: [] for key in wanted}
    first_row: dict[tuple[str, str], dict] = {}
    for member in PRODUCTION_FILES:
        for row in zip_csv(args.cache / "prod_csv.zip", member):
            key = (row["Wa_num"], row["Compltn_event_seq"])
            if key not in wanted:
                continue
            product = wanted[key][0]
            period = row["Prod_period"]
            history[key].append([f"{period[:4]}-{period[4:]}", float(row[PRODUCT_COLUMNS[product]] or 0),
                                 float(row["Prod_days"] or 0)])
            first_row.setdefault(key, row)

    codes = zip_csv(args.cache / "drill_csv.zip", "codes.csv")
    formations = {c["Code"]: c["Description"] for c in codes if c["Table ID"] == "FORT"}
    areas = {a["Area Code"]: a["Area Desc"] for a in zip_csv(args.cache / "drill_csv.zip", "area.csv")}
    with open(args.cache / "well_index.csv", encoding="latin-1", newline="") as handle:
        reader = csv.reader(handle)
        header = [h.strip() for h in next(reader)]
        names = {}
        for row in reader:
            names.setdefault(row[header.index("WA")].strip(), " ".join(row[header.index("Well Name")].split()))

    wells = []
    for wa, event, product, note in WELLS:
        key = (wa, event)
        rows = sorted(history[key])
        if not rows:
            raise SystemExit(f"well {wa}/{event} not found in the production files")
        first = first_row[key]
        wells.append({
            "id": f"{wa}-{event}",
            "name": names.get(wa, f"WA {wa}"),
            "uwi": first["UWI"],
            "field": areas.get(first["Area_code"], first["Area_code"]).title(),
            "formation": formations.get(first["Formtn_code"], first["Formtn_code"]).title(),
            "product": product,
            "unit": UNITS[product],
            "note": note,
            "months": rows,  # [YYYY-MM, volume in the month, producing days]
        })
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"source": SOURCE, "extracted_through": max(w["months"][-1][0] for w in wells), "wells": wells}
    OUTPUT.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)}: {len(wells)} wells", file=sys.stderr)


if __name__ == "__main__":
    main()
