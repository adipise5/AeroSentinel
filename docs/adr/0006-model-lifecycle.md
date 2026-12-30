# ADR 0006 · Local ML lifecycle and asset orchestration

Use separate PostgreSQL databases and roles for MLflow tracking/registry and Dagster run, event and schedule storage. Dagster orchestrates typed assets and records their dependencies. It calls the existing forecasting code to select a model from checksum-verified Gold. Model fitting and scoring stay in the forecasting package.

The development run records a dataset input, complete manifest, configuration, seed, split dates, fold results, and selection output. The evaluation step independently refits the selected algorithm on training rows and reproduces its validation MAE and RMSE. It packages the frozen development refit as an MLflow PyFunc with an input signature, input example, serialized estimator and a prediction fixture. This workflow uses the development interval.

Track training status in MLflow as `RUNNING`, `FINISHED` or `FAILED`. A separate evaluation tag records its outcome, and Dagster records the complete job outcome. Manifest verification and registration each retry twice with exponential backoff. Failure evidence is associated with the originating run. A new training retry has its own run ID.

Use S3 for MLflow artifacts and checksum the serialized estimator when reading the registry source. Registration deduplicates by configuration, algorithm and estimator digest. PostgreSQL advisory locks serialize application-level writes for an experiment, evaluation run or registry name. A successfully loaded and evaluated model can update `challenger`. Only an explicit operator bootstrap can initialize `champion`, and bootstrap preserves an existing version. PostgreSQL and S3 writes are separate operations. A registry retry can finish publishing a version created by an earlier attempt.

The weekly Dagster schedule is stopped by default. Its tick key combines the scheduled time with the configuration digest. Operators opt in to training from a pinned manifest. Changing the data requires supplying a new manifest in the schedule configuration. The local development scope uses the loopback S3 endpoint and a single-machine Dagster executor. It has no automatic promotion policy.

SQLAlchemy stays on the 2.0 line so the pinned PostgreSQL integrations use the installed Psycopg 2 driver. [MLflow tracking and artifact storage](https://mlflow.org/docs/latest/tracking) · [Dagster scheduling](https://docs.dagster.io/guides/automate/schedules)
