import csv
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from io import BytesIO, StringIO
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import polars as pl

ARCHIVE = "https://openaq-data-archive.s3.amazonaws.com/records/csv.gz"
UNITS = {"µg/m³", "μg/m³", "ug/m3"}
SCHEMA = {"station": pl.Int64, "measured_at": pl.Datetime("us", "UTC"), "pm25": pl.Float64}


class DelhiError(Exception):
    """An OpenAQ observation workflow could not complete."""


@dataclass(frozen=True)
class Station:
    location: int
    sensor: int
    name: str


STATIONS = (
    Station(235, 12235610, "Anand Vihar"),
    Station(17, 12234787, "R K Puram"),
    Station(50, 12234796, "Punjabi Bagh"),
    Station(6358, 12234778, "Mandir Marg"),
    Station(5630, 12234726, "Shadipur"),
    Station(6359, 12234735, "IHBAS, Dilshad Garden"),
    Station(5404, 12234702, "Pusa (IMD)"),
    Station(5627, 12234678, "CRRI Mathura Road"),
    Station(5626, 12234760, "DTU"),
    Station(5613, 12234753, "ITO"),
)


def timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("OpenAQ timestamps must carry a timezone.")
    return result.astimezone(UTC)


def concentration(value: object) -> float:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError("OpenAQ concentration must be numeric.")
    result = float(value)
    if not isfinite(result) or result < 0:
        raise ValueError("OpenAQ concentration must be finite and nonnegative.")
    return result


def get(request: Request, *, missing_ok: bool = False) -> bytes | None:
    for attempt in range(3):
        try:
            with urlopen(request, timeout=15) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise DelhiError(f"OpenAQ returned HTTP {exc.code}.") from None
            retry_after = exc.headers.get("Retry-After", "")
            if retry_after.isdecimal() and int(retry_after) > 30:
                raise DelhiError("OpenAQ requested a retry after more than 30 seconds.") from None
            delay = int(retry_after) if retry_after.isdecimal() else 2**attempt
        except (URLError, TimeoutError, OSError):
            if attempt == 2:
                raise DelhiError("OpenAQ network request failed after 3 attempts.") from None
            delay = 2**attempt
        time.sleep(delay)
    raise AssertionError("retry loop exhausted")


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def write_json(path: Path, data: dict) -> None:
    atomic_write(path, (json.dumps(data, sort_keys=True, indent=2) + "\n").encode())


def archive_day(cache: Path, station: Station, day: date) -> tuple[dict, list[tuple], int]:
    location = f"locationid={station.location}"
    filename = f"location-{station.location}-{day:%Y%m%d}.csv.gz"
    path = cache / location / f"{day:%Y/%m}" / filename
    url = f"{ARCHIVE}/{location}/year={day:%Y}/month={day:%m}/{filename}"
    payload = path.read_bytes() if path.exists() else get(Request(url), missing_ok=True)
    if payload is None:
        return {"url": url, "missing": True}, [], 0
    rows = []
    rejected = 0
    try:
        content = csv.DictReader(StringIO(gzip.decompress(payload).decode("utf-8-sig")))
        fields = {"location_id", "sensors_id", "parameter", "units", "datetime", "value"}
        if not fields.issubset(content.fieldnames or []):
            raise DelhiError(f"Unexpected archive schema at {url}.")
        for row in content:
            if row["parameter"] != "pm25":
                continue
            if row["sensors_id"] != str(station.sensor):
                continue
            try:
                if row["units"] not in UNITS or row["location_id"] != str(station.location):
                    raise ValueError("Unexpected PM2.5 units or location.")
                rows.append(
                    (station.location, timestamp(row["datetime"]), concentration(row["value"]))
                )
            except (TypeError, ValueError):
                rejected += 1
    except (OSError, EOFError, UnicodeError, csv.Error) as exc:
        raise DelhiError(f"Unable to read archive object {url}.") from exc
    if not path.exists():
        atomic_write(path, payload)
    return {"url": url, "sha256": sha256(payload).hexdigest()}, rows, rejected


def backfill(directory: Path, start: date, end: date) -> dict:
    count = (end - start).days
    if not 1 <= count <= 366:
        raise DelhiError("Backfill must cover between 1 and 366 days, with an exclusive end.")
    if end >= datetime.now(UTC).date():
        raise DelhiError("End must precede today so the final archive partition can close.")
    # Objects are partitioned by local date. Include the boundary object and filter in UTC.
    jobs = [
        (station, start + timedelta(days=offset))
        for station in STATIONS
        for offset in range(count + 1)
    ]
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda job: archive_day(directory / "raw", *job), jobs))
    frame = pl.DataFrame(
        [row for _, rows, _ in results for row in rows], schema=SCHEMA, orient="row"
    ).filter(
        pl.col("measured_at").is_between(
            datetime.combine(start, datetime.min.time(), UTC),
            datetime.combine(end, datetime.min.time(), UTC),
            closed="left",
        )
    )
    grouped = frame.group_by("station", "measured_at").agg(
        pl.col("pm25").first(), pl.col("pm25").n_unique().alias("distinct")
    )
    clean = grouped.filter(pl.col("distinct") == 1).drop("distinct").sort("station", "measured_at")
    counts = dict(clean.group_by("station").len().iter_rows())
    if len(counts) != len(STATIONS):
        missing = [station.name for station in STATIONS if station.location not in counts]
        raise DelhiError("No valid observations for: " + ", ".join(missing))
    output = BytesIO()
    clean.write_parquet(output)
    data = output.getvalue()
    digest = sha256(data).hexdigest()
    name = f"archive-{digest}.parquet"
    atomic_write(directory / name, data)
    summary = {
        "schema_version": 1,
        "source": "OpenAQ archive · CPCB",
        "start_utc": start.isoformat(),
        "end_utc_exclusive": end.isoformat(),
        "observations": clean.height,
        "invalid_rows": sum(rejected for _, _, rejected in results),
        "duplicate_rows": frame.height - grouped.height,
        "conflicting_timestamps_excluded": grouped.height - clean.height,
        "missing_files": sum("missing" in file for file, _, _ in results),
        "files": [file for file, _, _ in results],
        "stations": [
            {
                "location": station.location,
                "sensor": station.sensor,
                "name": station.name,
                "observations": counts[station.location],
            }
            for station in STATIONS
        ],
        "parquet": name,
        "parquet_sha256": digest,
    }
    write_json(directory / "backfill.json", summary)
    return {key: value for key, value in summary.items() if key != "files"}
