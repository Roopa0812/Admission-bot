"""Demo College's admission facts as rows for the four tool tables (Phase 6, step 3).

Tuition fees and seats are read from the institution's own spreadsheet
(data/institutions/demo_college/intake_and_fees_2027.csv). Hostel fees and calendar dates are
small constants copied from 05_hostel_and_facilities.md and 07_important_dates.md; a test compares
them with those documents, so the database and the documents cannot drift apart unnoticed.

Every value must come from the closed lists of the tool catalog, so a typo here fails loudly.
"""

import csv
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AdmissionDate, HostelFee, ProgrammeSeats, TuitionFee
from app.tools.catalog import EVENTS, PROGRAMMES, QUOTAS, ROOMS

DEMO_DIR = Path(__file__).resolve().parents[2] / "data" / "institutions" / "demo_college"
FEES_CSV = DEMO_DIR / "intake_and_fees_2027.csv"

_QUOTA_NAMES = {
    "merit": "merit",
    "management": "management",
    "nri / foreign national": "nri",
    "all": "all",  # postgraduate programmes have one fee for everybody
}

# (room_type, yearly amount in INR, what it includes) - 05_hostel_and_facilities.md
HOSTEL_FEES: tuple[tuple[str, int, str], ...] = (
    ("triple_sharing", 85000, "mess, Wi-Fi and weekly laundry"),
    ("double_sharing", 105000, "mess, Wi-Fi and weekly laundry"),
    ("single_ac", 160000, "mess, Wi-Fi and weekly laundry"),
)

# (event, label as the calendar names it, start, end or None) - 07_important_dates.md
IMPORTANT_DATES: tuple[tuple[str, str, date, date | None], ...] = (
    ("applications_open", "Online application opens", date(2027, 1, 4), None),
    ("early_bird_deadline", "Early-bird application deadline", date(2027, 2, 28), None),
    ("last_date_to_apply", "Last date to apply", date(2027, 4, 30), None),
    ("entrance_test", "DCE Entrance Test (DCET)", date(2027, 5, 16), None),
    ("results", "DCET results", date(2027, 6, 3), None),
    ("management_counselling", "Management quota counselling", date(2027, 6, 8), date(2027, 6, 12)),
    ("merit_counselling", "Merit quota counselling", date(2027, 6, 14), date(2027, 6, 25)),
    (
        "hostel_scholarship_deadline",
        "Scholarship and hostel application deadline",
        date(2027, 6, 30),
        None,
    ),
    ("orientation", "Orientation programme", date(2027, 7, 29), None),
    ("classes_begin", "Classes begin", date(2027, 8, 2), None),
)


def read_fee_csv(path: Path = FEES_CSV) -> tuple[list[tuple[str, str, int, str]], dict[str, int]]:
    """Return ([(programme, quota, amount, currency)], {programme: seats}) from the spreadsheet."""
    fees: list[tuple[str, str, int, str]] = []
    seats: dict[str, int] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            programme = row["Programme"].strip().removeprefix("B.Tech ").strip()
            quota = _QUOTA_NAMES.get(row["Quota"].strip().lower())
            if programme not in PROGRAMMES:
                raise ValueError(f"{path.name} line {line_no}: unknown programme {programme!r}")
            if quota is None or (quota != "all" and quota not in QUOTAS):
                raise ValueError(f"{path.name} line {line_no}: unknown quota {row['Quota']!r}")
            amount = int(row["Annual Tuition Fee"])
            total = int(row["Total Programme Seats"])
            if seats.setdefault(programme, total) != total:
                raise ValueError(f"{path.name} line {line_no}: {programme} has two seat totals")
            fees.append((programme, quota, amount, row["Currency"].strip().upper()))
    return fees, seats


def check_constants() -> None:
    """Fail loudly if the constants above use a value outside the catalog's closed lists."""
    for room, _, _ in HOSTEL_FEES:
        if room not in ROOMS:
            raise ValueError(f"unknown room type {room!r}")
    for event, _, _, _ in IMPORTANT_DATES:
        if event not in EVENTS:
            raise ValueError(f"unknown event {event!r}")


def _upsert(db: Session, model, key: dict, values: dict) -> bool:
    """Insert or update one row by its natural key. Returns True when a row was inserted."""
    row = db.scalar(select(model).filter_by(**key))
    if row is None:
        db.add(model(**key, **values))
        return True
    for name, value in values.items():
        setattr(row, name, value)
    return False


def load_demo_data(db: Session, tenant_id, csv_path: Path = FEES_CSV) -> dict[str, int]:
    """Create or refresh the demo rows of one tenant (safe to run again). Commits nothing: the
    caller decides. Returns how many rows were inserted per table."""
    check_constants()
    fees, seats = read_fee_csv(csv_path)
    added = {"tuition_fees": 0, "programme_seats": 0, "admission_dates": 0, "hostel_fees": 0}
    for programme, quota, amount, currency in fees:
        added["tuition_fees"] += _upsert(
            db, TuitionFee, {"tenant_id": tenant_id, "programme": programme, "quota": quota},
            {"amount": amount, "currency": currency},
        )
    for programme, total in seats.items():
        added["programme_seats"] += _upsert(
            db, ProgrammeSeats, {"tenant_id": tenant_id, "programme": programme}, {"seats": total}
        )
    for event, label, starts_on, ends_on in IMPORTANT_DATES:
        added["admission_dates"] += _upsert(
            db, AdmissionDate, {"tenant_id": tenant_id, "event": event},
            {"label": label, "starts_on": starts_on, "ends_on": ends_on},
        )
    for room, amount, includes in HOSTEL_FEES:
        added["hostel_fees"] += _upsert(
            db, HostelFee, {"tenant_id": tenant_id, "room_type": room},
            {"amount": amount, "currency": "INR", "includes": includes},
        )
    return added
