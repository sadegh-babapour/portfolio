"""Build content/forecast/wells.json, the example wells on /forecast, from the BC Energy
Regulator's public production data.

    .venv/bin/python scripts/forecast_extract.py [--cache DIR]

Downloads (about 400 MB in all; kept in --cache so a rerun is quick):
  prod_csv.zip      monthly production per well completion, 1954 to date
  drill_csv.zip     code tables (field areas, formations)
  well_index.csv    well names
and writes two files:
  content/forecast/wells.json   the hand-picked example wells (WELLS below)
  content/forecast/field.json   the gas fields (every well, for the roll-up and type curve)
                                and the oil fields (monthly field totals, for the water-oil
                                ratio): GAS_FIELDS and OIL_FIELDS below
from https://www.bc-er.ca/data-reports/data-centre/ . Licence: BC Energy Regulator Open Data
Licence (https://bc-er.ca/files/gis/BCER-Open-Data-Licence.pdf), which allows reuse with the
credit line written into the output.

The wells were picked from completions whose first production was in 2012-2019 and that still
produced in 2026: a spread of clean Montney gas and oil declines, two that want b above 1,
and one whose recent production broke away from its decline. Only the primary product's
monthly volume and producing days are kept, with the monthly water volume.

Fields are chosen by rule, not by hand, so they carry no survivor bias from picking good
wells: every completion of one operator on one map sheet in one formation, with true first
production (first month's cumulative equals its volume) in the years given, or every
completion in a pool (area + formation). Wells that stopped early stay in.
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
PRODUCTION_FILES = ("zone_prd_1954_to_2006.csv", "zone_prd_2007_to_2015.csv", "zone_prd_2016_to_2024.csv", "zone_prd_2025_to_present.csv")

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
# Gas fields for the roll-up and type curve: one operator's development of one formation on
# one map sheet, chosen by rule (first word of the well name = operator). Every well is kept,
# because the roll-up and the type curve are built from the wells one by one.
GAS_FIELDS = (
    {
        "id": "swan-lake",
        "name": "Swan Lake Montney gas",
        "operator": "MURPHY",
        "map_sheet": "093-P-09",
        "formation_code": "5000",  # Montney
        "first_years": (2012, 2022),
        "note": ("Every horizontal Montney gas well one operator brought on at Swan Lake (map "
                 "sheet 093-P-09) from 2012 on: a development programme drilled pad by pad."),
    },
    {
        "id": "kobes",
        "name": "Kobes Montney gas",
        "operator": "CNRL",
        "map_sheet": "094-B-09",
        "formation_code": "5000",
        "first_years": (2012, 2022),
        "note": ("Every Montney gas well one operator brought on at Kobes (map sheet 094-B-09) "
                 "from 2012 on: the largest group here, most of it drilled in 2016-2017."),
    },
    {
        "id": "laprise",
        "name": "Laprise Montney gas",
        "operator": "TOURMALINE",
        "map_sheet": "094-H-05",
        "formation_code": "5000",
        "first_years": (2012, 2022),
        "note": ("Every Montney gas well one operator brought on at Laprise (map sheet 094-H-05) "
                 "from 2015 on: a younger programme, with its biggest year in 2021, so the type curve "
                 "rests on shorter histories."),
    },
    {
        "id": "blueberry",
        "name": "Blueberry Montney gas",
        "operator": "PETRONAS",
        "map_sheet": "094-A-13",
        "formation_code": "5000",
        "first_years": (2012, 2022),
        "note": ("Every Montney gas well one operator brought on at Blueberry (map sheet "
                 "094-A-13) from 2013 on, most of them in 2020-2021: a small, young group, so watch "
                 "the P10-P90 spread."),
    },
)
# Oil fields for the water-oil ratio: only the field total is kept (monthly oil, water and
# the number of wells producing). Either a whole pool (area + formation, every completion
# since 1954) or one operator's group as above. fit_start is the default start of the WOR
# line, chosen where the field-wide trend settles (see the receipt for the numbers).
OIL_FIELDS = (
    {
        "id": "hay-river",
        "name": "Hay River Bluesky heavy oil",
        "operator": "HARVEST",
        "map_sheet": "094-I-09",
        "formation_code": "2600",  # Bluesky
        "first_years": (2012, 2022),
        "fit_start": None,  # a year after first oil
        "note": ("Every horizontal Bluesky heavy-oil well one operator brought on at Hay River "
                 "(map sheet 094-I-09) from 2012 on, including those that have stopped. The water "
                 "cut has climbed steadily with cumulative oil: the textbook case."),
    },
    {
        "id": "boundary-lake",
        "name": "Boundary Lake pool",
        "area_code": "2000",
        "formation_code": "4535",  # Boundary Lake
        "fit_start": "1990-01",
        "note": ("BC's largest oil pool, on production since 1955 and waterflooded for decades: "
                 "every completion in the pool. The water cut rises slowly, so the WOR line runs "
                 "far into the future while the oil rate declines."),
    },
    {
        "id": "birch",
        "name": "Birch Baldonnel pool",
        "area_code": "1260",
        "formation_code": "4100",  # Baldonnel
        "fit_start": None,
        "note": ("A small oil pool on production since 1977: every completion in the pool. Here the "
                 "oil-rate limit, not the water cut, ends the forecast."),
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

    def operator_group(spec, wa: str) -> bool:
        name = names.get(wa, "")
        return name.split(" ", 1)[0] == spec["operator"] and spec["map_sheet"] in name

    wanted = {(wa, event): (product, note) for wa, event, product, note in WELLS}
    gas_of = {}  # WA number -> its gas field, by name
    for spec in GAS_FIELDS:
        for wa in names:
            if operator_group(spec, wa):
                gas_of[wa] = spec
    history: dict[tuple[str, str], list] = {}
    water: dict[tuple[str, str], dict[str, float]] = {}
    first_row: dict[tuple[str, str], dict] = {}
    life: dict[tuple[str, str], list[float]] = {}  # lifetime [gas, oil]: is it a gas well?
    # Oil fields: monthly totals {field id: {month: [oil, water, wells producing]}}, and per
    # completion its rows until we know whether it passes an operator group's first-year rule.
    oil_totals: dict[str, dict[str, list]] = {spec["id"]: {} for spec in OIL_FIELDS}
    oil_rows: dict[tuple[str, str], list] = {}
    oil_group_of = {}
    for spec in OIL_FIELDS:
        if "operator" in spec:
            for wa in names:
                if operator_group(spec, wa):
                    oil_group_of[wa] = spec
    pools = {(s["area_code"], s["formation_code"]): s for s in OIL_FIELDS if "area_code" in s}

    completions: dict[str, set] = {spec["id"]: set() for spec in OIL_FIELDS}
    area_of: dict[str, str] = {}

    def add_oil(spec, month: str, oil: float, water_m3: float) -> None:
        row = oil_totals[spec["id"]].setdefault(month, [0.0, 0.0, 0])
        row[0] += oil
        row[1] += water_m3
        row[2] += oil > 0

    for member in PRODUCTION_FILES:
        for row in zip_csv(args.cache / "prod_csv.zip", member):
            key = (row["Wa_num"], row["Compltn_event_seq"])
            period = row["Prod_period"]
            month = f"{period[:4]}-{period[4:]}"
            oil = float(row[PRODUCT_COLUMNS["oil"]] or 0)
            water_m3 = float(row[WATER_COLUMN] or 0)
            pool = pools.get((row["Area_code"], row["Formtn_code"]))
            if pool:
                add_oil(pool, month, oil, water_m3)
                completions[pool["id"]].add(key)
            group = oil_group_of.get(key[0])
            if group and row["Formtn_code"] == group["formation_code"]:
                oil_rows.setdefault(key, []).append((month, oil, water_m3))
                first_row.setdefault(key, row)
            spec = gas_of.get(key[0])
            if key in wanted:
                product = wanted[key][0]
            elif spec and row["Formtn_code"] == spec["formation_code"]:
                product = "gas"
            else:
                continue
            history.setdefault(key, []).append(
                [month, float(row[PRODUCT_COLUMNS[product]] or 0), float(row["Prod_days"] or 0)])
            water.setdefault(key, {})[month] = water_m3
            first_row.setdefault(key, row)
            totals = life.setdefault(key, [0.0, 0.0])
            totals[0] += float(row[PRODUCT_COLUMNS["gas"]] or 0)
            totals[1] += oil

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

    def true_start(row: dict, product: str, years: tuple[int, int]) -> bool:
        """First production inside the years, and the file holds the first month (its
        cumulative equals its volume)."""
        volume = float(row[PRODUCT_COLUMNS[product]] or 0)
        cumulative = float(row[CUM_COLUMNS[product]] or 0)
        return years[0] <= int(row["Prod_period"][:4]) <= years[1] and abs(cumulative - volume) <= 1

    wells = [record(wa, event, product, note) for wa, event, product, note in WELLS]
    write(OUTPUT, {"source": SOURCE, "extracted_through": max(w["months"][-1][0] for w in wells),
                   "wells": wells})

    # Gas fields: every gas completion in the group (lifetime gas over 1.5 e3m3 per m3 of
    # oil, so oil wells in the same formation stay out) with a true start in the years.
    fields, members = [], {}
    for spec in GAS_FIELDS:
        chosen = []
        for (wa, event), row in sorted(first_row.items()):
            if gas_of.get(wa) is not spec or row["Formtn_code"] != spec["formation_code"]:
                continue
            if (wa, event) in wanted and wanted[(wa, event)][0] != "gas":
                continue
            gas, oil = life.get((wa, event), (0.0, 0.0))
            if gas <= 0 or (oil > 0 and gas / oil < 1.5):
                continue
            if not true_start(row, "gas", spec["first_years"]):
                continue
            chosen.append(record(wa, event, "gas", f"One of the {spec['name']} wells."))
        chosen.sort(key=lambda w: (w["months"][0][0], w["id"]))
        if not chosen:
            raise SystemExit(f"no wells for {spec['id']}")
        fields.append({"id": spec["id"], "name": spec["name"], "map_sheet": spec["map_sheet"],
                       "product": "gas", "note": spec["note"], "formation": chosen[0]["formation"],
                       "area": chosen[0]["field"], "wells": [w["id"] for w in chosen]})
        for w in chosen:
            members[w["id"]] = w

    # Oil fields: operator groups pass the same first-year rule, then add up.
    for key, rows in oil_rows.items():
        spec = oil_group_of[key[0]]
        if true_start(first_row[key], "oil", spec["first_years"]):
            completions[spec["id"]].add(key)
            area_of[spec["id"]] = first_row[key]["Area_code"]
            for month, oil, water_m3 in rows:
                add_oil(spec, month, oil, water_m3)
    oil_fields = []
    for spec in OIL_FIELDS:
        totals = oil_totals[spec["id"]]
        if not totals:
            raise SystemExit(f"no production for {spec['id']}")
        months = [[m, round(v[0], 1), round(v[1], 1), v[2]] for m, v in sorted(totals.items())]
        formation = formations.get(spec["formation_code"], spec["formation_code"]).title()
        code = spec.get("area_code") or area_of[spec["id"]]
        area = areas.get(code, code).title()
        count = len(completions[spec["id"]])
        if "area_code" in spec:
            rule = f"all {count} completions in the pool"
        else:
            rule = f"{count} completions on map sheet {spec['map_sheet']}"
        oil_fields.append({"id": spec["id"], "name": spec["name"], "area": area, "formation": formation,
                           "rule": rule, "completions": count, "fit_start": spec["fit_start"], "note": spec["note"],
                           "months": months})  # [YYYY-MM, oil m3, water m3, wells producing]
    write(FIELD_OUTPUT, {"source": SOURCE,
                         "extracted_through": max(w["months"][-1][0] for w in members.values()),
                         "fields": fields, "wells": list(members.values()), "oil_fields": oil_fields})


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
    extra = f", {len(payload['oil_fields'])} oil field totals" if "oil_fields" in payload else ""
    print(f"wrote {path.relative_to(ROOT)}: {len(payload['wells'])} wells{extra}", file=sys.stderr)


if __name__ == "__main__":
    main()
