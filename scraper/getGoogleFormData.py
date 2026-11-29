#!/usr/bin/env python3
"""Read the current Forms response tabs and update participation score columns.

The public scoreboard only receives aggregate counts. Photo-release consent
is deliberately NOT a condition for Hanukkah scoring. Publication requires approval.
"""
import argparse
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import gspread
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SEASON_CONFIG = ROOT / "public/assets/config/season.json"

# Use the actual 2026 gathering Form's linked response workbook, not the
# archived 2022 workbook. Its response tab is still 'Form Responses 1'.
GATHERING_SHEET_ID = "1CygL3GcCUlX1hKqQi8j7eFy_K73_RKYPWycWs8uJlW4"
HANUKKAH_SHEET_ID = "1WwpnVdW94jdvtyxVhNxNk2zz120Z57xu_2OkjcoVs2M"
CURRENT_TAB = "Form Responses 1"

# These prefix matches are grounded in the actual final 2026 Sheets' headers.
# They tolerate trailing spaces and punctuation, but reject missing or
# duplicate/ambiguous required questions rather than silently publishing 0.
GATHERING_FIELDS = {
    "timestamp": "timestamp",
    "host": "name",
    "school": "which school are you supporting?",
    "affiliation": "affiliation",
    "attendees": "who was in attendance at your event?",
    "venue": "where was your event?",
    "photo": "please submit photos of your event!",
}
HANUKKAH_FIELDS = {
    "timestamp": "timestamp",
    "name": "name",
    "email": "non-school affiliated email",
    "school": "which school are you supporting?",
    "qualifies": "are you an alumni that graduated in the past 15 years, or a parent of one?",
    "graduation_year": "graduation year (if applicable)",
    "photo": "submit your photo here!",
    "photo_release": "photo release:",
}


@dataclass
class SubmittedData:
    """Aggregated participation counts for both sides."""

    hokies: int = 0
    hoos: int = 0

    def increment(self, school: str) -> None:
        if school == "uva":
            self.hoos += 1
        elif school == "vt":
            self.hokies += 1
        else:
            raise ValueError("Unsupported school in participation response")


def _normalize(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip().casefold()


def _school(value: str) -> str:
    school = _normalize(value)
    if school in {"brody", "uva", "university of virginia", "brody jewish center",
                  "hillel at uva", "university"} or "brody" in school or re.search(r"\buva\b", school):
        return "uva"
    if school in {"vt", "hillel at vt", "virginia tech", "hillel at virginia tech"} or "tech" in school:
        return "vt"
    # Unknown non-empty school names must not silently turn into zero counts.
    raise ValueError("Unrecognized school in participation response")


def _in_season(value: str, season_year: int) -> bool:
    timestamp = pd.to_datetime(value, errors="coerce")
    if pd.isna(timestamp):
        raise ValueError("Invalid response timestamp")
    return timestamp.year == season_year


def _attendee_identity(value: str) -> str:
    """Remove trailing affiliation/class-year notes from a person's name.

    Form respondents commonly write "Someone Example (College 2019)" while
    entering "Someone Example" as the host. These are the same attendee.
    """
    return re.sub(r"(?:\\s+\\([^()]*\\))+$", "", _normalize(value)).strip()


def _attendance_names(value: str) -> set[str]:
    """Handle comma, semicolon and newline lists; dedupe annotated names."""
    return {name for part in re.split(r"[,;\\n\\r]+", value)
            if (name := _attendee_identity(part))}



def _gathering_identity(record: dict[str, str], season_year: int) -> tuple | None:
    """Get a stable identity for an eligible in-person gathering."""
    if not _in_season(record["timestamp"], season_year):
        return None
    school = _school(record["school"])
    affiliation = _normalize(record["affiliation"])
    if not ("alum" in affiliation or "current parent" in affiliation):
        return None
    venue = _normalize(record["venue"])
    if not venue or any(token in venue for token in
                        ("virtual", "zoom", "online", "google meet", "teams meeting")):
        return None
    # The attendee list might already contain the host.
    attendees = _attendance_names(record["attendees"])
    host = _attendee_identity(record["host"])
    if host:
        attendees.add(host)
    if len(attendees) < 4 or not record["photo"]:
        return None
    return (school, _normalize(record["timestamp"]), host, venue,
            tuple(sorted(attendees)))


def _hanukkah_identity(record: dict[str, str], season_year: int) -> tuple | None:
    """Resolve an eligible submitter without consulting photo-release consent."""
    if not _in_season(record["timestamp"], season_year):
        return None
    school = _school(record["school"])
    eligibility = _normalize(record["qualifies"])
    if eligibility in {"no", "false"}:
        return None
    if not eligibility.startswith("yes"):
        raise ValueError("Unrecognized Hanukkah eligibility answer")
    if not record["photo"]:
        return None
    email = _normalize(record["email"])
    if not email:
        raise ValueError("Hanukkah response missing email for deduplication")
    return school, email


def parse_response_rows(rows, fields: dict[str, str]) -> list[dict[str, str]]:
    """Resolve current response headers once using the shared Forms contract."""
    if not rows:
        raise ValueError("Response Sheet has no header row")
    headers = [_normalize(h) for h in rows[0]]
    column_indexes = {}
    for name, prefix in fields.items():
        matches = [index for index, header in enumerate(headers)
                   if header == prefix or header.startswith(prefix + " ")]
        if not matches and prefix.endswith(":"):
            matches = [index for index, header in enumerate(headers)
                       if header.startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Response Sheet column missing or ambiguous: {name}")
        column_indexes[name] = matches[0]
    output = []
    for row in rows[1:]:
        if not any(str(cell).strip() for cell in row):
            continue
        output.append({name: str(row[index]).strip() if index < len(row) else ""
                       for name, index in column_indexes.items()})
    return output


class SubmissionUpdater:
    """Read current Forms response tabs, validate and update the result CSV."""

    def __init__(self, credentials_path: str, results_csv_path: str,
                 season_year: int | None = None):
        self.gc = gspread.service_account(filename=credentials_path)
        self.response_rows = {}
        self.results_csv_path = results_csv_path
        self.df = pd.read_csv(results_csv_path)
        if season_year is None:
            season_year = int(json.loads(SEASON_CONFIG.read_text(encoding="utf-8"))["year"])
        self.season_year = season_year

    def _response_rows(self, sheet_id: str, fields: dict[str, str]) -> list[dict[str, str]]:
        rows = self.gc.open_by_key(sheet_id).worksheet(CURRENT_TAB).get_all_values()
        self.response_rows[sheet_id] = rows
        return parse_response_rows(rows, fields)

    def get_alumni_gatherings(self) -> SubmittedData:
        """Count distinct qualifying in-person gatherings of >=4 including host."""
        data = SubmittedData()
        seen = set()
        for record in self._response_rows(GATHERING_SHEET_ID, GATHERING_FIELDS):
            identity = _gathering_identity(record, self.season_year)
            if identity is None or identity in seen:
                continue
            seen.add(identity)
            data.increment(identity[0])
        return data

    def get_hanukkah_photos(self) -> SubmittedData:
        """Count unique eligible participants, independent of photo release."""
        data = SubmittedData()
        seen_emails = set()
        for record in self._response_rows(HANUKKAH_SHEET_ID, HANUKKAH_FIELDS):
            identity = _hanukkah_identity(record, self.season_year)
            if identity is None or identity in seen_emails:
                continue
            seen_emails.add(identity)
            data.increment(identity[0])
        return data

    def _write_results_atomically(self) -> None:
        """Preserve the last good CSV if a write or rename fails."""
        destination = Path(self.results_csv_path)
        temporary_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="", dir=destination.parent,
                prefix=".cwkc-results-", suffix=".tmp", delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                self.df.to_csv(temporary, index=False)
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def update_results(self, dry_run: bool = False) -> SubmittedData:
        """Validate both inputs before writing the existing scoreboard schema."""
        gatherings = self.get_alumni_gatherings()
        photos = self.get_hanukkah_photos()
        columns = ("uva_alumni_gatherings", "vt_alumni_gatherings",
                   "uva_hanukkah_photos", "vt_hanukkah_photos")
        if len(self.df) != 1 or any(column not in self.df.columns for column in columns):
            raise ValueError("Results CSV does not match the 2026 participation schema")
        self.df.loc[0, "uva_alumni_gatherings"] = gatherings.hoos
        self.df.loc[0, "vt_alumni_gatherings"] = gatherings.hokies
        self.df.loc[0, "uva_hanukkah_photos"] = photos.hoos
        self.df.loc[0, "vt_hanukkah_photos"] = photos.hokies
        print(f"Gatherings: UVA={gatherings.hoos}, VT={gatherings.hokies}")
        print(f"Hanukkah submitters: UVA={photos.hoos}, VT={photos.hokies}")
        if dry_run:
            print("Read-only preview: results CSV was not written")
        else:
            self._write_results_atomically()
            print("Results CSV updated")
        return photos


def main() -> None:
    parser = argparse.ArgumentParser(description="Import aggregate CWKC participation scores")
    parser.add_argument("--dry-run", action="store_true",
                        help="Read both Sheets and preview counts; do not modify CSV")
    parser.add_argument("--photos-output", type=Path,
                        help="Generate approved gallery assets into a fresh directory")
    parser.add_argument("--photos-only", action="store_true",
                        help="Do not read or update the scoreboard")
    parser.add_argument("--credentials-file", default="spreadsheet_credentials.json")
    parser.add_argument("--results-csv", default="../public/assets/csv/results.csv")
    args = parser.parse_args()
    if args.photos_only and not args.photos_output:
        parser.error("--photos-only requires --photos-output")
    if args.dry_run and args.photos_output:
        parser.error("--dry-run cannot generate gallery files")
    response_rows = None
    if not args.photos_only:
        updater = SubmissionUpdater(args.credentials_file, args.results_csv)
        updater.update_results(dry_run=args.dry_run)
        response_rows = updater.response_rows
    if args.photos_output:
        from scraper.getPhotos import sync_photos
        sync_photos(args.credentials_file, args.photos_output, response_rows)


if __name__ == "__main__":
    main()
