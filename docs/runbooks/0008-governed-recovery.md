# Runbook · Govern recovery and model activation

[Start the PostgreSQL, Dagster and object-store environment](0005-model-lifecycle.md). From the repository root, source `scripts/lifecycle-env.sh`, select the registry and lake through the existing environment variables, and bootstrap an initial champion through the Layer 4 workflow.

## Initialize the deployment

Save a policy file in the ignored workspace, using the normalized stations from the Gold manifest. The other release thresholds use the documented defaults when omitted.

```sh
mkdir -p .aerosentinel
cat > .aerosentinel/release-policy.json <<'JSON'
{"stations":["aotizhongxin","changping","dingling"]}
JSON
uv run --locked aerosentinel recover init .aerosentinel/release-policy.json
uv run --locked aerosentinel recover load-active
```

The initialization command prompts for `INIT <registry-name>`. For a legacy champion, compare the complete package against a trusted copy of the original artifact and review its contents. To inspect the digest without invoking model code, run `aerosentinel recover artifact-digest VERSION`. Pass the independently reviewed value as `--trusted-legacy-digest SHA256`. New candidate packages carry the digest recorded during training.

## Work from an active incident

Use the incident ID from the [monitoring runbook](0006-monitoring.md). The default SQLite path is `.aerosentinel/monitoring/history.sqlite`. For a different path, add `--database PATH` directly after `recover`. Each request stores its evidence and generation. An optional `--advice FILE` takes the Layer 6 `report` object and records it for review.

For a performance or drift incident, create an evaluation request with a new Gold snapshot. Use a period after both source manifests end. The snapshot checksum, candidate version, and incident ID below are placeholders.

```sh
cat > .aerosentinel/shadow.json <<'JSON'
{
  "candidate": 2,
  "window": {
    "snapshot": "EVALUATION_MANIFEST_SHA256",
    "start": "2014-04-01T00:00:00Z",
    "end": "2014-04-08T00:00:00Z"
  }
}
JSON
uv run --locked aerosentinel recover request INCIDENT_ID evaluate --payload .aerosentinel/shadow.json
uv run --locked aerosentinel recover execute EVALUATION_REQUEST_ID
uv run --locked aerosentinel recover status EVALUATION_REQUEST_ID
```

A completed evaluation with `result.passed=true` can support a promotion on the same confirmed performance incident. Inspect the window, station scores, evidence digest and artifact hash before approving.

```sh
printf '%s\n' '{"evaluation_id":"EVALUATION_REQUEST_ID"}' > .aerosentinel/promotion.json
uv run --locked aerosentinel recover request INCIDENT_ID promote --payload .aerosentinel/promotion.json
uv run --locked aerosentinel recover approve PROMOTION_REQUEST_ID
uv run --locked aerosentinel recover execute PROMOTION_REQUEST_ID
uv run --locked aerosentinel recover load-active
uv run --locked aerosentinel recover reconcile
```

Approve from a local terminal by typing `APPROVE <request-id>`. The CLI prints the requested action and payload and records the OS account. Inspect `active`, `previous`, `generation`, `synced_generation` and `alias_error` using `recover active`. If reconciliation fails, inspect the registry and repeat `recover reconcile` after recovery. `lifecycle load champion` resolves the authoritative pointer for a governed model.

| Action | Evidence required | Result |
| --- | --- | --- |
| `no_action` | Any recognized monitoring incident | Records the decision. |
| `quarantine` | Schema, missingness or data-quality breach | With approval, blocks overlapping manifests from governed training and release. Scope is the affected governed station when identifiable, otherwise all stations. |
| `repair` | Data-quality, freshness or latency breach | Queues an evidence-linked repair request for operator triage. |
| `retrain --payload TRAINING_CONFIG` | Confirmed performance breach on the active model | With approval and cooldown, runs the existing Dagster job and may register a challenger. |
| `evaluate --payload SHADOW_CONFIG` | Confirmed performance or drift breach on the active model | Scores candidate and champion on the same mature labels. |
| `promote --payload PROMOTION_CONFIG` | Current passing evaluation on the same confirmed performance incident | With approval, advances the active pointer and retains its predecessor. |
| `reject --payload REJECTION_CONFIG` | Confirmed performance or drift breach | With approval, denies future activation of the registered version in `{"candidate": VERSION}`. |
| `rollback` | Confirmed performance or latency breach on the active model | With approval, verifies and activates the retained version and rejects the displaced version. |

Rollback uses the same request, approve, execute and reconcile commands. Supply the incident for the currently active model when requesting rollback. Check the returned state and result before treating a command as complete. Use the resulting generation and two version digests to confirm that recovery took effect. Monitoring owns incident closure and can resolve it after enough healthy windows.

Requests are immutable and deduplicated by incident and action. A stale generation or denied release needs a fresh eligible incident and evaluation. If a worker process was interrupted, inspect Dagster and MLflow before using `recover abandon REQUEST_ID`. The command checks for a live execution lock and records a terminal failure after operator confirmation. Cooldown remains in effect after abandonment. Repair requests and quarantine records retain their input evidence. To resume governed work after quarantine, publish a snapshot whose input window clears the blocked interval, including the 24-hour feature lookback and the forecast horizon.

[Reproduce the release evaluation and fault matrix](../experiments/layer7.md)
