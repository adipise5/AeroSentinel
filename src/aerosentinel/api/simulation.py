from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from aerosentinel.monitoring.scenarios import (
    CASES,
    REFERENCE_END,
    START,
    configuration,
    make_bundle,
)
from aerosentinel.monitoring.store import database, history

from .contracts import IncidentSummary, SimulationInput, SimulationReport


def simulate(body: SimulationInput) -> SimulationReport:
    from aerosentinel.monitoring.store import run

    stream = f"simulation-{body.scenario}-{body.seed}"
    baseline = make_bundle("stable", 300 + body.seed, reference=True)
    injected = make_bundle(body.scenario, 100 + body.seed)
    windows = 15
    with (
        TemporaryDirectory(prefix="aerosentinel-simulation-") as directory,
        database(Path(directory) / "isolated.sqlite") as db,
    ):
        config = configuration(stream)
        for hour in range(1, windows + 1):
            run(
                db,
                config,
                baseline,
                injected,
                REFERENCE_END,
                START + timedelta(hours=hour),
                include_evidently=False,
            )
        incidents = [
            IncidentSummary.model_validate(row) for row in history(db, stream)["incidents"]
        ]
    return SimulationReport(
        simulated=True,
        scenario=body.scenario,
        seed=body.seed,
        windows=windows,
        expected_rules=sorted({rule for rule, _ in CASES[body.scenario]}),
        incidents=incidents,
    )
