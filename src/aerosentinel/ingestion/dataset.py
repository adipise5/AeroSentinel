import csv
import hashlib
import io
import json
import time
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import UTC, datetime
from heapq import merge
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion import IngestionError

SOURCE = "uci-beijing-501"
ARCHIVE_URL = (
    "https://archive.ics.uci.edu/static/public/501/beijing+multi+site+air+quality+data.zip"
)
ARCHIVE_SHA256 = "b04da438b2f331ac0ffd45aebdfec0d20d2367feb5f6948c4b1f7ce1191e33c4"
STATIONS_ARCHIVE = "PRSA2017_Data_20130301-20170228.zip"
MAX_DOWNLOAD = 16 * 1024 * 1024
BEIJING = ZoneInfo("Asia/Shanghai")
COLUMNS = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "SO2": "so2",
    "NO2": "no2",
    "CO": "co",
    "O3": "o3",
    "TEMP": "temperature",
    "PRES": "pressure",
    "DEWP": "dew_point",
    "RAIN": "rain",
    "WSPM": "wind_speed",
}


def dataset_path(workspace: Path) -> Path:
    return workspace / "datasets" / SOURCE / "source.zip"


def verify_checksum(archive: Path) -> str:
    if not archive.is_file():
        raise IngestionError(f"Dataset archive missing at {archive}. Run ingestion fetch first.")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != ARCHIVE_SHA256:
        raise IngestionError(f"Dataset checksum mismatch at {archive}. Expected {ARCHIVE_SHA256}.")
    return digest


def _download() -> bytes:
    for attempt in range(3):
        try:
            with urlopen(ARCHIVE_URL, timeout=15) as response:
                data = response.read(MAX_DOWNLOAD + 1)
            if len(data) > MAX_DOWNLOAD:
                raise IngestionError("UCI archive exceeds the download size limit.")
            return data
        except (URLError, TimeoutError) as exc:
            retryable = not isinstance(exc, HTTPError) or exc.code == 429 or exc.code >= 500
            if not retryable or attempt == 2:
                raise IngestionError(f"UCI download failed: {exc}") from exc
            time.sleep(0.5 * 2**attempt)
    raise AssertionError("unreachable")


def _atomic_write(path: Path, contents: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(contents)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def fetch_dataset(archive: Path) -> dict[str, str | int]:
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        data = _download()
        if hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256:
            raise IngestionError("Downloaded UCI bytes do not match the pinned checksum.")
        _atomic_write(archive, data)

    manifest = {
        "source": SOURCE,
        "title": "Beijing Multi-Site Air Quality",
        "creator": "Song Chen",
        "doi": "10.24432/C5RK5G",
        "publisher": "UCI Machine Learning Repository",
        "license": "CC-BY-4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "url": ARCHIVE_URL,
        "sha256": verify_checksum(archive),
        "bytes": archive.stat().st_size,
        "verified_at": datetime.now(UTC).isoformat(),
    }
    _atomic_write(
        archive.with_name("provenance.json"), json.dumps(manifest, indent=2).encode() + b"\n"
    )
    return manifest


def _station_rows(
    stream: io.TextIOWrapper, station: str, start: datetime | None, end: datetime | None
) -> Iterator[tuple[datetime, str, dict[str, float | None]]]:
    previous = None
    for row in csv.DictReader(stream):
        parts = [int(row[name]) for name in ("year", "month", "day", "hour")]
        event_time = datetime(*parts, tzinfo=BEIJING).astimezone(UTC)
        if row["station"] != station or (previous is not None and event_time <= previous):
            raise IngestionError(f"Unexpected station or time ordering in {station}.")
        previous = event_time
        if end is not None and event_time >= end:
            return
        if start is None or event_time >= start:
            yield (
                event_time,
                station,
                {
                    key: None if row[column] == "NA" else float(row[column])
                    for column, key in COLUMNS.items()
                },
            )


def observations(
    archive: Path,
    stations: tuple[str, ...] = (),
    start: datetime | None = None,
    end: datetime | None = None,
) -> Iterator[ObservationEvent]:
    """Stream a verified half-open UTC selection ordered by event time, then station."""
    if start is not None and end is not None and end <= start:
        raise IngestionError("Selection end must be after start.")
    verify_checksum(archive)
    with (
        ExitStack() as stack,
        ZipFile(archive) as outer,
        ZipFile(io.BytesIO(outer.read(STATIONS_ARCHIVE))) as inner,
    ):
        files = {
            Path(name).name.split("_")[2]: name
            for name in inner.namelist()
            if Path(name).name.startswith("PRSA_Data_") and name.endswith(".csv")
        }
        if unknown := set(stations) - files.keys():
            raise IngestionError(f"Unknown station(s): {', '.join(sorted(unknown))}")
        streams = [
            _station_rows(
                stack.enter_context(io.TextIOWrapper(inner.open(files[station]), encoding="utf-8")),
                station,
                start,
                end,
            )
            for station in sorted(set(stations) or files.keys())
        ]
        for event_time, station, measurements in merge(*streams, key=lambda row: row[:2]):
            yield ObservationEvent(
                event_id=f"{station}:{event_time:%Y%m%dT%H%M%SZ}",
                source=SOURCE,
                entity_id=station,
                event_time=event_time,
                ingested_at=datetime.now(UTC),
                measurements=measurements,
            )
