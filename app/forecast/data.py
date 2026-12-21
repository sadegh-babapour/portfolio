"""Monthly histories for the forecast: the bundled example wells (content/forecast/wells.json),
the gas fields for the roll-up (every well) and the oil fields for the water-oil ratio (field
totals only), both in content/forecast/field.json; all built by scripts/forecast_extract.py.
Also visitor uploads (date,rate CSV text).

Rates are per day. "calendar" divides a month's volume by the days in the month (what the
well delivered over time, the basis for volumes and EUR); "producing" divides by the days
the well actually produced (what it can do when on, useful to see past shut-ins).
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from app.forecast.service import Month, add_months, days_in_month, months_between

WELLS_FILE = Path(__file__).resolve().parents[2] / "content" / "forecast" / "wells.json"
FIELD_FILE = WELLS_FILE.with_name("field.json")
RATE_BASES = ("calendar", "producing")

# Field units for the display: 1 e3m3 = 35.3147 Mcf; 1 m3 = 6.28981 bbl.
UNIT_SYSTEMS = ("metric", "field")
FIELD_FACTOR = {"e3m3": ("Mcf", 35.3147), "m3": ("bbl", 6.28981)}

MAX_UPLOAD_BYTES = 200_000
MAX_UPLOAD_MONTHS = 1200
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m", "%Y/%m/%d", "%Y/%m", "%m/%d/%Y", "%d/%m/%Y")


@dataclass(frozen=True)
class Well:
    id: str
    name: str
    uwi: str
    field: str
    formation: str
    product: str
    unit: str
    note: str
    months: tuple[tuple[str, float, float], ...]  # (YYYY-MM, volume, producing days)
    water: tuple[float, ...] = ()  # m3 of water in each of those months (empty if not bundled)

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "uwi": self.uwi, "field": self.field,
                "formation": self.formation, "product": self.product, "unit": self.unit,
                "note": self.note, "first_month": self.months[0][0], "last_month": self.months[-1][0]}


@dataclass(frozen=True)
class FieldGroup:
    id: str
    name: str
    area: str
    formation: str
    map_sheet: str
    product: str
    note: str
    well_ids: tuple[str, ...]


@dataclass(frozen=True)
class OilField:
    """An oil field as one monthly total: the water-oil ratio is a field-level forecast."""
    id: str
    name: str
    area: str
    formation: str
    rule: str  # which completions are in it, in words
    completions: int
    fit_start: str | None  # default start of the WOR line (None = a year after first oil)
    note: str
    months: tuple[tuple[str, float, float, int], ...]  # (YYYY-MM, oil m3, water m3, wells producing)


def _well(w: dict) -> Well:
    return Well(w["id"], w["name"], w["uwi"], w["field"], w["formation"], w["product"],
                w["unit"], w["note"], tuple(tuple(m) for m in w["months"]), tuple(w.get("water", ())))


@lru_cache(maxsize=1)
def load_catalogue() -> dict:
    """{"source", "extracted_through", "wells": every well by id, "examples": the hand-picked
    example ids in order, "fields": gas fields by id, "oil_fields": oil field totals by id}.
    A well can be both an example and a field member; it is stored once."""
    payload = json.loads(WELLS_FILE.read_text(encoding="utf-8"))
    wells = {w["id"]: _well(w) for w in payload["wells"]}
    examples = tuple(wells)
    fields: dict[str, FieldGroup] = {}
    oil_fields: dict[str, OilField] = {}
    extracted = payload["extracted_through"]
    if FIELD_FILE.exists():
        field_payload = json.loads(FIELD_FILE.read_text(encoding="utf-8"))
        for w in field_payload["wells"]:
            wells.setdefault(w["id"], _well(w))
        for f in field_payload["fields"]:
            fields[f["id"]] = FieldGroup(f["id"], f["name"], f["area"], f["formation"], f["map_sheet"],
                                         f["product"], f["note"], tuple(f["wells"]))
        for f in field_payload.get("oil_fields", ()):
            oil_fields[f["id"]] = OilField(f["id"], f["name"], f["area"], f["formation"], f["rule"],
                                           f["completions"], f["fit_start"], f["note"],
                                           tuple(tuple(m) for m in f["months"]))
        extracted = max(extracted, field_payload["extracted_through"])
    return {"source": payload["source"], "extracted_through": extracted, "wells": wells,
            "examples": examples, "fields": fields, "oil_fields": oil_fields}


def unit_label(unit: str, system: str) -> tuple[str, float]:
    """(label, factor from the stored metric unit)."""
    if system == "field":
        return FIELD_FACTOR[unit]
    return unit, 1.0


def well_history(well: Well, *, basis: str = "calendar", factor: float = 1.0) -> list[Month]:
    """The well's months with the gaps filled: a month with no record produced nothing."""
    if basis not in RATE_BASES:
        raise ValueError(f"rate basis must be one of {', '.join(RATE_BASES)}")
    records = {key: (volume, days) for key, volume, days in well.months}
    first = _month(well.months[0][0])
    last = _month(well.months[-1][0])
    history = []
    for i in range(months_between(first, last) + 1):
        month = add_months(first, i)
        volume, days = records.get(month.strftime("%Y-%m"), (0.0, 0.0))
        volume *= factor
        divisor = days_in_month(month) if basis == "calendar" else days
        rate = volume / divisor if divisor > 0 else 0.0
        history.append(Month(month, rate, volume, days))
    return history


def _month(text: str) -> date:
    year, month = text.split("-")[:2]
    return date(int(year), int(month), 1)


def parse_upload(text: str, *, factor: float = 1.0) -> list[Month]:
    """A visitor's CSV: a date column and a rate column (volume per day), header optional.
    Daily or monthly rows; rows in the same month are averaged. Missing months count as
    zero. Nothing is stored."""
    if len(text.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise ValueError(f"the file is over {MAX_UPLOAD_BYTES // 1000} KB")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    sums: dict[date, list[float]] = {}
    for line_number, row in enumerate(csv.reader(io.StringIO(text), dialect), start=1):
        cells = [c.strip() for c in row if c.strip()]
        if not cells:
            continue
        if len(cells) < 2:
            raise ValueError(f"line {line_number}: expected a date and a rate")
        when = _parse_date(cells[0])
        try:
            rate = float(cells[1].replace(",", ""))
        except ValueError:
            rate = None
        if when is None or rate is None:
            if line_number == 1:
                continue  # a header row
            raise ValueError(f"line {line_number}: could not read '{cells[0]}, {cells[1]}' as a date and a rate")
        if rate < 0:
            raise ValueError(f"line {line_number}: the rate is negative")
        sums.setdefault(date(when.year, when.month, 1), []).append(rate)
    if not sums:
        raise ValueError("no rows with a date and a rate")
    first, last = min(sums), max(sums)
    span = months_between(first, last) + 1
    if span > MAX_UPLOAD_MONTHS:
        raise ValueError(f"the history spans more than {MAX_UPLOAD_MONTHS} months")
    history = []
    for i in range(span):
        month = add_months(first, i)
        rates = sums.get(month)
        rate = (sum(rates) / len(rates) * factor) if rates else 0.0
        history.append(Month(month, rate, rate * days_in_month(month), None))
    return history


def _parse_date(text: str) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None
