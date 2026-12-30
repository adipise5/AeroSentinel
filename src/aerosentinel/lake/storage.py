import hashlib
import io
import json
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
import duckdb
import polars as pl
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import BaseModel


class LakeError(RuntimeError):
    """The requested lake operation could not complete."""


class Artifact(BaseModel):
    dataset: str
    key: str
    sha256: str
    bytes: int
    rows: int


class Manifest(BaseModel):
    version: int = 1
    schemas: dict[str, int | str]
    selection: dict
    quality: dict
    artifacts: list[Artifact]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ObjectStore:
    def __init__(self, endpoint: str, bucket: str) -> None:
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name="us-east-1",
            config=Config(
                signature_version=UNSIGNED,
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=10,
            ),
        )

    def initialize(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            try:
                self.client.create_bucket(Bucket=self.bucket)
            except ClientError as creation:
                if creation.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                    raise

    def read(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            return body.read()

    def put_immutable(self, key: str, data: bytes) -> None:
        for attempt in range(3):
            try:
                self.client.put_object(Bucket=self.bucket, Key=key, Body=data, IfNoneMatch="*")
                return
            except ClientError as exc:
                status = exc.response["ResponseMetadata"]["HTTPStatusCode"]
                if status == 412:
                    if sha256(self.read(key)) != sha256(data):
                        raise LakeError(
                            f"Existing object failed checksum validation: {key}"
                        ) from exc
                    return
                if status != 409 or attempt == 2:
                    raise
                time.sleep(0.1 * (attempt + 1))


def write_dataset(
    store: ObjectStore,
    dataset: str,
    frame: pl.DataFrame,
    date_column: str | None,
) -> list[Artifact]:
    if date_column and frame.height:
        partitions = frame.with_columns(
            pl.col(date_column).dt.strftime("%Y-%m").alias("_month")
        ).partition_by("_month", as_dict=True)
    else:
        partitions = {("unknown" if date_column else "all",): frame}

    artifacts = []
    for (month,), part in sorted(partitions.items(), key=lambda item: item[0][0] or ""):
        if "_month" in part.columns:
            part = part.drop("_month")
        buffer = io.BytesIO()
        part.write_parquet(buffer, compression="zstd", statistics=True)
        data = buffer.getvalue()
        digest = sha256(data)
        key = f"{dataset}/month={month or 'unknown'}/{digest}.parquet"
        store.put_immutable(key, data)
        artifacts.append(
            Artifact(dataset=dataset, key=key, sha256=digest, bytes=len(data), rows=part.height)
        )
    return artifacts


def publish_manifest(store: ObjectStore, manifest: Manifest) -> str:
    data = json.dumps(
        manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    digest = sha256(data)
    store.put_immutable(f"manifests/{digest}.json", data)
    return digest


def verify_snapshot(store: ObjectStore, snapshot: str) -> dict:
    data = store.read(f"manifests/{snapshot}.json")
    if sha256(data) != snapshot:
        raise LakeError("Snapshot manifest checksum mismatch.")
    manifest = Manifest.model_validate_json(data)
    rows: Counter[str] = Counter()
    with TemporaryDirectory(prefix="aerosentinel-verify-") as directory, duckdb.connect() as db:
        for index, artifact in enumerate(manifest.artifacts):
            parquet = store.read(artifact.key)
            if len(parquet) != artifact.bytes or sha256(parquet) != artifact.sha256:
                raise LakeError(f"Parquet checksum mismatch: {artifact.key}")
            path = Path(directory) / f"{index}.parquet"
            path.write_bytes(parquet)
            (count,) = db.execute("SELECT count(*) FROM read_parquet(?)", [str(path)]).fetchone()
            if count != artifact.rows:
                raise LakeError(f"Parquet row count mismatch: {artifact.key}")
            rows[artifact.dataset] += count
            path.unlink()
    return {"snapshot": snapshot, "rows": dict(rows), "files": len(manifest.artifacts)}
