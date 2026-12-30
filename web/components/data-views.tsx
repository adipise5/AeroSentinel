import Link from "next/link";
import { Activity, ChartNoAxesCombined, Database, GitBranch } from "lucide-react";
import { Button } from "@/components/ui/button";
import { BlockError, Empty, Heading, Metric, Panel, State, Table } from "@/components/common";
import { Chart, ForecastLegend } from "@/components/charts";
import { IngestionReadout } from "@/components/ingestion";
import { get } from "@/lib/api";
import type { Evaluation, Ingestion, Page, Quality, Signal, Window } from "@/lib/contracts";
import { label, number, scalar, stamp } from "@/lib/format";

export function Signals({ signals, empty }: { signals: Signal[]; empty: string }) {
  return signals.length ? <div className="card-body signal-grid">{signals.map((signal) => <details key={`${signal.rule}:${signal.scope}`}>
    <summary><span>{label(signal.rule)} · {label(signal.scope)}</span><State value={signal.status} /></summary>
    <pre>{JSON.stringify(signal.evidence, null, 2)}</pre>
  </details>)}</div> : <Empty title={empty} />;
}

export async function DataPage({ snapshot }: { snapshot?: string }) {
  const [stream, windows, report] = await Promise.all([
    get<Ingestion>("/v1/dashboard/ingestion"), get<Page<Window>>("/v1/data-quality?limit=10"),
    snapshot && /^[a-f0-9]{64}$/.test(snapshot) ? get<Quality>(`/v1/data-quality/snapshots/${snapshot}`) : null,
  ]);
  const current = windows.data?.items[0];
  return <div className="stack">
    <Heading title="Data Operations" subtitle="Inspect delivery acknowledgements, quality checks, and Gold snapshot provenance." />
    <IngestionReadout initial={stream} />
    <div className="columns equal">
      <Panel title="Latest quality checks" subtitle={current ? `${current.stream} · ${stamp(current.window_end)}` : "Persisted monitoring evidence"}>
        {windows.error ? <BlockError explanation={windows.error} /> : <Signals signals={current?.signals ?? []} empty="No quality windows recorded" />}
      </Panel>
      <Panel title="Gold snapshot report" subtitle="Quality and missing values from the verified manifest" aside={<Database size={17} className="text-muted" aria-hidden />}>
        <div className="card-body pt-0">
          <form action="/data" className="fields">
            <label className="field min-w-0 flex-1">Manifest SHA-256<input type="text" name="snapshot" minLength={64} maxLength={64} pattern="[a-f0-9]{64}" defaultValue={snapshot} required placeholder="Paste snapshot digest" /></label>
            <Button variant="outline" type="submit">Inspect</Button>
          </form>
          {report?.error ? <BlockError explanation={report.error} /> : report?.data ? <div className="mt-4">
            <dl className="kv">
              <dt>Bronze receipts</dt><dd>{number(report.data.bronze_rows)}</dd>
              <dt>Silver observations</dt><dd>{number(report.data.silver_rows)}</dd>
              <dt>Quarantined</dt><dd>{number(report.data.quarantine_rows)}</dd>
              <dt>Gold feature rows</dt><dd>{number(report.data.feature_rows)}</dd>
              <dt>Missing labels</dt><dd>{number(report.data.missing_targets)}</dd>
            </dl>
            <details className="mt-3 text-sm"><summary>Missing values by field</summary><dl className="kv mt-2">{Object.entries(report.data.missing).sort().map(([name, count]) => <div key={name} className="contents"><dt>{label(name)}</dt><dd>{number(count)}</dd></div>)}</dl></details>
          </div> : <Empty title={snapshot ? "Enter a valid manifest digest" : "Select a snapshot"} detail="Use the manifest checksum returned by the lake build." />}
        </div>
      </Panel>
    </div>
    <Panel title="Pipeline evidence" subtitle="Recent monitoring windows and station freshness">
      {windows.error ? <BlockError explanation={windows.error} /> : windows.data?.items.length ? <Table columns={["Window end", "Stream", "Freshness checks", "Quality breaches"]}>
        {windows.data.items.map((row) => <tr key={row.evidence_id}><td>{stamp(row.window_end)}</td><td>{row.stream}</td><td>{row.signals.filter((s) => s.rule === "freshness" && s.status === "healthy").length} / {row.signals.filter((s) => s.rule === "freshness").length} healthy</td><td>{row.signals.filter((s) => s.status === "breach").length}</td></tr>)}
      </Table> : <Empty title="No pipeline evidence yet" detail="Monitoring windows appear here after a monitor run." />}
    </Panel>
  </div>;
}

export async function ModelHealthPage({ station }: { station?: string }) {
  const [result, monitor] = await Promise.all([
    get<Evaluation>("/v1/dashboard/model-health?limit=100"), get<Page<Window>>("/v1/monitoring/metrics?limit=20"),
  ]);
  const data = result.data;
  const stationNames = Object.keys(data?.stations ?? {});
  const chosen = station && stationNames.includes(station) ? station : stationNames[0];
  const segment = data?.rows.filter((row) => row.station === chosen) ?? [];
  const drift = new Map<string, Signal>();
  for (const row of monitor.data?.items ?? []) {
    if (data?.version && row.model.version !== data.version) continue;
    for (const signal of row.signals) {
      if (!signal.rule.includes("drift")) continue;
      const key = `${signal.rule}:${signal.scope}`;
      if (!drift.has(key)) drift.set(key, signal);
    }
  }
  const score = data?.total;
  const unit = score?.matched ? "µg/m³ · matched sample" : "Waiting for matched labels";
  return <div className="stack">
    <Heading title="Model Health" subtitle="Review measured forecast error, station performance, and windowed drift." />
    <div className="metrics">
      <Metric title="MAE" icon={Activity} value={number(score?.mae, 2)} hint={unit} />
      <Metric title="RMSE" icon={ChartNoAxesCombined} value={number(score?.rmse, 2)} hint={unit} />
      <Metric title="Label coverage" icon={Database} value={score?.sample_count ? `${number(100 * score.matched / score.sample_count, 1)}%` : "—"} hint={score ? `${score.matched} of ${score.sample_count} forecast targets` : "Sample unavailable"} />
      <Metric title="Model version" icon={GitBranch} value={data?.version ? `v${data.version}` : "—"} hint={data?.availability ? label(data.availability) : "No attributed predictions"} />
    </div>
    <div className="columns">
      <Panel title="Actual vs. forecast" subtitle={chosen ? `${label(chosen)} · target time in UTC · µg/m³` : "Latest API forecasts with available Gold labels"} aside={stationNames.length > 1 ? <form className="fields" action="/model-health">
        <label className="field"><span className="sr-only">Station</span><select name="station" aria-label="Station" defaultValue={chosen}>{stationNames.map((name) => <option key={name} value={name}>{label(name)}</option>)}</select></label><Button type="submit" variant="outline">Apply</Button>
      </form> : undefined}>
        {result.error ? <BlockError explanation={result.error} /> : segment.length ? <>
          <figure className="figure"><div className="mb-2"><ForecastLegend /></div><Chart kind="forecast" points={segment} /><figcaption>Observed points appear when a matching target label is available.</figcaption></figure>
          <details className="card-body pt-0 text-sm"><summary>View plotted values</summary><Table columns={["Target UTC", "Forecast", "Observed"]}>{segment.map((row) => <tr key={row.target_at}><td>{stamp(row.target_at)}</td><td>{number(row.forecast, 2)}</td><td>{number(row.actual, 2)}</td></tr>)}</Table></details>
        </> : <Empty title="No forecast sample" detail="Create an API forecast using a verified Gold snapshot." />}
      </Panel>
      <Panel title="Drift signals" subtitle="Latest persisted checks by rule and scope">
        {monitor.error ? <BlockError explanation={monitor.error} /> : <Signals signals={[...drift.values()]} empty="No drift checks recorded for this model" />}
      </Panel>
    </div>
    <Panel title="Station performance" subtitle="MAE and RMSE over verified labels">
      {result.error ? <BlockError explanation={result.error} /> : stationNames.length ? <Table columns={["Station", "Matched", "MAE (µg/m³)", "RMSE (µg/m³)"]}>
        {stationNames.map((name) => { const row = data!.stations[name]; return <tr key={name}><td><Link className="table-link" href={`/model-health?station=${encodeURIComponent(name)}`} prefetch={false}>{label(name)}</Link></td><td>{row.matched} / {row.sample_count}</td><td>{scalar(row.mae)}</td><td>{scalar(row.rmse)}</td></tr>; })}
      </Table> : <Empty title="No station metrics yet" detail="Station scores require stored forecasts and matching observed targets." />}
    </Panel>
  </div>;
}
