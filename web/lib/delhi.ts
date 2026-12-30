import { get } from "@/lib/api";

type Reading = { measured_at: string; pm25: number };
type Forecast = {
  origin: string;
  issued_at: string | null;
  target_at: string;
  feature_hour_end: string;
  pm25: number;
  model: string;
  artifact_sha256: string | null;
  fallback_reason: "release_unavailable" | "missing_model_inputs" | "model_unavailable" | null;
};
type Score = { scored: number; usable_labels: number; mae: number | null; rmse: number | null };

export type DelhiStation = { location: number; name: string; latest: Reading | null; forecast: Forecast | null };
export type DelhiMode = "live" | "archive";
export type DelhiSeriesPoint = { target_at: string; actual: number | null; forecast: number | null; reference?: number };
export type LiveAccuracy = {
  window_days: number;
  minimum_pairs: number;
  label_delay_hours: number;
  models: { model: string; artifact_sha256: string | null; issued: number; scored: number; mae: number | null; rmse: number | null }[];
};

export type DelhiDashboard = {
  mode: DelhiMode;
  model: string;
  station: number;
  stations: DelhiStation[];
  series: DelhiSeriesPoint[];
  readings: Reading[];
  archive_observations: number | null;
  live_accuracy: LiveAccuracy | null;
  collection: { end_utc_exclusive: string; failed_stations: number } | null;
  benchmark: {
    model: string;
    archive_sha256: string;
    simulated_archive_delay_minutes: number;
    target_start_utc: string;
    target_end_utc_exclusive: string;
    overall: Score;
    stations: (Score & { station: number; name: string })[];
  } | null;
};

export function getDelhi(station?: string, source?: string) {
  const query = new URLSearchParams();
  if (station && /^[0-9]{1,9}$/.test(station)) query.set("station", station);
  if (source === "live" || source === "archive") query.set("source", source);
  return get<DelhiDashboard>(`/v1/delhi/dashboard?${query}`);
}

type TestScore = { n: number; mae: number | null; rmse: number | null };

export type DelhiTraining = {
  selected: string;
  station: number;
  stations: Pick<DelhiStation, "location" | "name">[];
  test_start: string;
  test_end: string;
  reporting_delay_minutes: number;
  validation: Record<string, TestScore>;
  test: Record<string, TestScore>;
  station_test: Record<string, TestScore>;
  series: DelhiSeriesPoint[];
};

export function getDelhiTraining(station?: string) {
  const query = station && /^[0-9]{1,9}$/.test(station) ? `?station=${station}` : "";
  return get<DelhiTraining | null>(`/v1/delhi/training${query}`);
}
