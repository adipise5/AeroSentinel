# Runbook · Build and verify the Medallion lake

Start the local S3 profile from the repository root. It publishes a loopback-only development S3 endpoint without credentials. Use it on this local machine. Only the S3 port is published.

```sh
uv sync --locked
docker compose -f infra/compose.yaml --profile lake up -d
uv run --locked aerosentinel ingestion fetch
uv run --locked aerosentinel ingestion batch \
  --station Aotizhongxin --station Changping --station Dingling \
  --start 2013-12-31 --end 2014-04-02 --database .aerosentinel/layer2-benchmark.sqlite
```

After SeaweedFS is accepting S3 requests, publish the three-station historical backtest. The inbox includes warm-up observations and boundary coverage.

```sh
uv run --locked aerosentinel lake build \
  --database .aerosentinel/layer2-benchmark.sqlite \
  --station Aotizhongxin --station Changping --station Dingling \
  --start 2014-01-01T00:00Z --end 2014-04-01T00:00Z \
  --as-of 2014-04-01T01:00Z --availability historical-replay
uv run --locked aerosentinel lake verify SNAPSHOT_SHA_FROM_BUILD
```

Omit `--database` to read the Layer 1 streaming inbox. The Bronze and Silver tables reflect the whole inbox at read time. The dates, station selection and as-of apply to Gold. Use `AEROSENTINEL_LAKE_ENDPOINT` and `AEROSENTINEL_LAKE_BUCKET` to select storage. The Compose host port defaults to 18333 and can be changed with `AEROSENTINEL_S3_PORT`. Update the endpoint accordingly.

## Dataset contract

- **Bronze events.** Lossless received bytes plus topic, partition, offset, receipt time and provenance kind. Reprocessing a Kafka offset with the same bytes keeps one receipt. A repeated payload at a new offset remains a separate receipt. Legacy rows represent the evidence available before the receipt journal existed.
- **Silver observations.** Station IDs are lowercased with whitespace and underscores normalized to hyphens. Timestamps are UTC. The earliest available valid observation wins each station hour. Exact repeats are counted, conflicting IDs or station hours are quarantined, and malformed observations, negative pollutant values and key mismatches get explicit reason codes. Missing measurements remain null.
- **Gold features.** For every requested station and origin, exact-hour PM2.5 lags cover offsets 0, 1, 2, 3, 6, 12 and 24. Rolling mean, maximum and count cover three and 24 hours inclusive of the origin. Weather uses the origin-hour observation when available. Temporal features use UTC hour, weekday and month.
- **Gold labels.** The key is station and origin, and PM2.5 is joined at exactly origin plus the configured horizon, one hour by default. A missing target or target unavailable at the snapshot cutoff remains null. Use the feature table for inference. Join labels for training, filter null targets, and apply the training fold's own label availability cutoff.

A build returns a snapshot ID. Its manifest under `manifests/<id>.json` carries schema versions, selection, expected UCI source checksum, quality counts and artifact checksums, sizes and row counts. Read only the objects listed in the chosen manifest. After a write failure, rerun the same immutable build. The prior snapshot remains valid. If verification reports a checksum mismatch, investigate the named object before using that snapshot.

The S3 profile can be stopped with `docker compose -f infra/compose.yaml --profile lake stop`. The named volume retains the snapshots.
