# Runbook · Reproduce the PM2.5 experiment

Provision the lake and create the three-station inbox using the [Medallion runbook](0003-medallion-lake.md). From the repository root, use the current Gold feature schema and a one-hour horizon.

```sh
uv sync --locked
uv run --locked aerosentinel lake build \
  --database .aerosentinel/layer2-benchmark.sqlite \
  --station Aotizhongxin --station Changping --station Dingling \
  --start 2014-01-01T00:00Z --end 2014-04-01T00:00Z \
  --as-of 2014-04-01T01:00Z --availability historical-replay --horizon-hours 1
```

Pass the returned snapshot ID to selection and use a new run directory.

```sh
uv run --locked aerosentinel forecast select SNAPSHOT_ID \
  --train-until 2014-02-24T00:00Z --validation-until 2014-03-14T00:00Z \
  --trials 6 --out .aerosentinel/forecast/layer3-reproduction
uv run --locked aerosentinel forecast evaluate .aerosentinel/forecast/layer3-reproduction
```

The run directory contains the development report in `selection.json`, checksummed Joblib models, and the final audit in `test.json`. Load model artifacts from a trusted local run directory. The Gold snapshot ID can change when source receipt metadata changes during reingestion. Repeating the pinned historical simulation with the same Gold values and seed reproduces the statistical results. Single-row latency reflects local hardware and current process load.

The test audit is for the previously fixed experiment. Keep promotion and subsequent development comparisons on other periods. Use the manifest's horizon to interpret both the target and the seasonal reference. For a different horizon, regenerate Gold and start a separate forecast run. Review the [experiment report](../experiments/layer3.md) for measured results and limitations.

The reference run's fitted artifacts are in `.aerosentinel/forecast/layer3-reference`. Its Gold objects remain in the `aerosentinel-layer3-check` Compose volume in bucket `layer3-forecast`. To reuse that snapshot on the development machine, bring up the lake profile with `docker compose -p aerosentinel-layer3-check -f infra/compose.yaml --profile lake up -d` and set `AEROSENTINEL_LAKE_BUCKET=layer3-forecast`.
