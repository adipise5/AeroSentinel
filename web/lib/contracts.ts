export type Page<T> = { items: T[]; limit: number; offset: number; next_offset: number | null };
export type Target = { version: number; package_sha256: string };
export type Champion = { model: string; active: Target; previous: Target | null; generation: number; synced_generation: number };
export type Overview = {
  predictions_24h: number; prediction_buckets: number[]; start: string; generated_at: string;
  open_incidents: number; critical_incidents: number; monitor_configured: boolean;
};
export type Signal = { rule: string; scope: string; status: string; severity: string; evidence: Record<string, unknown> };
export type Window = { evidence_id: string; stream: string; window_start: string; window_end: string; model: Model; signals: Signal[] };
export type Model = { name: string; version: number };
export type Incident = {
  id: string; stream: string; rule: string; scope: string; kind: string; severity: string;
  state: string; started_at: string; opened_at: string; closed_at: string | null; evidence_id: string;
};
export type Evidence = { evidence_id: string; window_start: string; window_end: string; signals: Signal[] };
export type Transition = { state: string; at: string; evidence_id: string };
export type Ingestion = { status: "observed" | "unavailable" | "unconfigured"; counters: Record<string, number> | null; rate_per_second: number | null; sample_at: string | null };
export type Quality = {
  snapshot: string; bronze_rows: number; silver_rows: number; duplicate_deliveries: number;
  quarantine_rows: number; rejections: Record<string, number>; missing: Record<string, number>;
  arrival_over_one_hour_rows: number; feature_rows: number; missing_targets: number;
};
export type Score = { sample_count: number; matched: number; mae: number | null; rmse: number | null };
export type Pair = { station: string; target_at: string; forecast: number; actual: number | null };
export type Evaluation = { snapshot: string | null; version: number | null; availability: string | null; rows: Pair[]; total: Score; stations: Record<string, Score> };
export type Version = { model: Model; status: string; verified: boolean; created_at: string; package_sha256: string | null };
export type Versions = { items: Version[]; next_cursor: string | null };
export type Experiment = {
  model: {
    metadata: { model: Model; run_id: string; dataset_version: string; feature_version: string; metrics: Record<string, number> };
    algorithm: string; horizon_hours: number; dagster_run_id: string;
  };
  config: { train_until: string; validation_until: string; trials: number };
  status: string;
};
export type Advice = {
  suspected_cause: string; recommended_action: string; confidence: string; missing_evidence: string[];
  evidence_refs: { snapshot: string; fact: string; rule: string; scope: string }[];
};
export type Simulation = { simulated: true; scenario: string; seed: number; windows: number; expected_rules: string[]; incidents: Incident[] };
export type Job = {
  id: string; incident: string; kind: string; state: string; approved_by: string | null; recovery_id: string | null;
  payload: Record<string, unknown>; created_at: string; updated_at: string; error_code: string | null;
  result: { recovery_state: string | null; recovery_result: Record<string, unknown> | null; investigation: Advice | null; simulation: Simulation | null } | null;
};
export type Release = { id: string; incident: string; action: string; state: string; created_at: string; payload: Record<string, unknown>; result: Record<string, unknown> | null };
export type Rejection = { version: number; request_id: string };
