import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
from dagster import Definitions, build_schedule_context
from pydantic import ValidationError

from aerosentinel.config import Settings
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.backend import RegistryBackend
from aerosentinel.governance.contracts import Action, Policy, State, Target
from aerosentinel.governance.engine import Engine
from aerosentinel.lake.storage import LakeError
from aerosentinel.lifecycle import training
from aerosentinel.lifecycle.contracts import TrainingConfig
from aerosentinel.lifecycle.definitions import defs, selection_config, weekly_pm25
from aerosentinel.lifecycle.tracking import Lifecycle

SNAPSHOT = "a" * 64
CONFIG = {
    "snapshot": SNAPSHOT,
    "train_until": "2014-02-24T00:00:00Z",
    "validation_until": "2014-03-14T00:00:00Z",
    "trials": 1,
}


def test_contract_rejects_reversed_splits() -> None:
    with pytest.raises(ValidationError, match="Train cutoff"):
        TrainingConfig.model_validate(CONFIG | {"train_until": "2014-04-01T00:00:00Z"})


def test_dagster_definitions_load_and_schedule_has_stable_tick_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Definitions.validate_loadable(defs)
    path = tmp_path / "scheduled.json"
    path.write_text(json.dumps(CONFIG))
    monkeypatch.setenv("AEROSENTINEL_TRAINING_CONFIG", str(path))
    with build_schedule_context(
        scheduled_execution_time=datetime(2026, 12, 28, 3, tzinfo=UTC)
    ) as context:
        (first,) = weekly_pm25.evaluate_tick(context).run_requests
        (second,) = weekly_pm25.evaluate_tick(context).run_requests
    assert first.run_key == second.run_key
    assert first.run_config == selection_config(TrainingConfig.model_validate(CONFIG))


@pytest.mark.lifecycle_integration
def test_tracking_registration_load_reproducibility_and_failed_training(
    monkeypatch: pytest.MonkeyPatch,
    record_property,
) -> None:
    snapshot = os.getenv("AEROSENTINEL_TEST_LIFECYCLE_SNAPSHOT")
    if not snapshot:
        pytest.skip(
            "Configure the local lifecycle services and set AEROSENTINEL_TEST_LIFECYCLE_SNAPSHOT."
        )
    namespace = f"test-lifecycle-{uuid4().hex[:12]}"
    settings = Settings(
        mlflow_model=namespace, mlflow_experiment=namespace, mlflow_artifact_bucket=namespace
    )
    service = Lifecycle(settings)
    config = TrainingConfig.model_validate(CONFIG | {"snapshot": snapshot})
    job = defs.resolve_job_def("train_and_register_pm25")

    def execute(specification=config):
        return job.execute_in_process(
            run_config=selection_config(specification),
            resources={"lifecycle": service},
            raise_on_error=False,
        )

    first = execute()
    assert first.success
    registered = first.output_for_node("registered_candidate")["metadata"]
    version = registered["model"]["version"]
    assert service.bootstrap(version) == {"champion": version}
    assert service.inspect_alias("champion")["smoke"] == "passed"
    assert service.client.get_run(registered["run_id"]).inputs.dataset_inputs

    second = execute()
    assert second.success
    assert second.output_for_node("registered_candidate")["metadata"] == registered
    recreated_run = second.output_for_node("trained_forecast")
    assert recreated_run != registered["run_id"]
    old = service.read_json(registered["run_id"], "development-evaluation.json")
    new = service.read_json(recreated_run, "development-evaluation.json")
    assert new["validation"] == old["validation"]
    assert new["artifact_sha256"] == old["artifact_sha256"]

    distinct = execute(config.model_copy(update={"trials": 2}))
    assert distinct.success
    challenger = distinct.output_for_node("registered_candidate")["metadata"]["model"]["version"]
    assert challenger > version
    assert int(service.alias("champion").version) == version
    with pytest.raises(LakeError, match="champion already exists"):
        service.bootstrap(challenger)

    release = os.getenv("AEROSENTINEL_TEST_RELEASE_SNAPSHOT")
    if release:
        backend = RegistryBackend(service)
        policy = Policy(stations=["aotizhongxin", "changping", "dingling"])
        fact = {
            "rule": "performance",
            "scope": "global",
            "opening_evidence": "a" * 64,
            "state": "open",
            "model": {"name": namespace, "version": version},
        }
        engine = Engine(service.uri, namespace, backend, lambda _: fact)
        engine.initialize(policy, None, "integration-operator")
        candidate = service.client.get_model_version(namespace, str(challenger))
        target = Target(version=challenger, package_sha256=candidate.tags["package_sha256"])
        original_package = backend._package

        @contextmanager
        def corrupt_download(entry):
            with original_package(entry) as package:
                metadata = package / "MLmodel"
                metadata.write_bytes(metadata.read_bytes() + b"\n# controlled corruption\n")
                yield package

        with monkeypatch.context() as tampering:
            tampering.setattr(backend, "_package", corrupt_download)
            with pytest.raises(RecoveryError, match="package checksum mismatch"):
                backend.verify(target)
        record_property("real_downloaded_package_tamper_rejected", "true")
        assert engine.active()["active"]["version"] == version
        request = engine.request(
            "release-smoke",
            Action.EVALUATE,
            {
                "candidate": challenger,
                "window": {
                    "snapshot": release,
                    "start": "2014-04-01T00:00Z",
                    "end": "2014-04-08T00:00Z",
                },
            },
        )
        started = perf_counter()
        result = engine.execute(request["id"])
        record_property("real_shadow_seconds", round(perf_counter() - started, 4))
        record_property("real_shadow", json.dumps(result["result"], sort_keys=True))
        assert result["state"] == State.REJECTED, result["result"]
        assert not result["result"]["gates"]["mae_improvement"]
        assert result["result"]["gates"]["reproducibility"]
        assert result["result"]["gates"]["label_coverage"]
        promotion = engine.request(
            "release-smoke", Action.PROMOTE, {"evaluation_id": request["id"]}
        )
        engine.approve(promotion["id"], "integration-operator")
        assert engine.execute(promotion["id"])["state"] == State.REJECTED
        assert engine.active()["active"]["version"] == version
        assert service.inspect_alias("champion")["smoke"] == "passed"
        with pytest.raises(LakeError, match="model is governed"):
            service.bootstrap(challenger)

    def fail(*args, **kwargs):
        raise RuntimeError("injected training failure")

    monkeypatch.setattr(training, "train", fail)
    failed = execute()
    assert not failed.success
    assert failed.failure_data_for_node("trained_forecast") is not None
    experiment = service.client.get_experiment_by_name(namespace)
    (failed_run,) = service.client.search_runs(
        [experiment.experiment_id], f"tags.dagster_run_id = '{failed.run_id}'"
    )
    assert failed_run.info.status == "FAILED"
    with pytest.raises(LakeError, match="Registration requires"):
        service.register(failed_run.info.run_id)
    assert int(service.alias("champion").version) == version
    assert int(service.alias("challenger").version) == challenger
