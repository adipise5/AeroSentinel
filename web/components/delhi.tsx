import Link from "next/link";
import { Activity, ChartColumn, Clock, Database, MapPin, Wind } from "lucide-react";
import { Chart, ForecastLegend } from "@/components/charts";
import { BlockError, Empty, Heading, Metric, Panel, Table } from "@/components/common";
import { Button, buttonVariants } from "@/components/ui/button";
import { get } from "@/lib/api";
import { LiveRefresh } from "@/components/nav";
import { getDelhi, getDelhiTraining, type DelhiDashboard, type LiveAccuracy } from "@/lib/delhi";
import { number, stamp } from "@/lib/format";

const archiveHelp = "Run the Delhi archive backfill to load historical readings.";
const liveHelp = "Start the Delhi OpenAQ collector. Recent data appear after a successful poll.";
const liveModelNames: Record<string, string> = {
  "delhi-openaq-gradient-boosting-v1": "Gradient boosting",
  "delhi-openaq-persistence-v1": "Persistence",
};
const fallbackReasons = {
  release_unavailable: "The configured model release could not be read.",
  missing_model_inputs: "No eligible station hour matched the trained model’s timing.",
  model_unavailable: "The trained model could not produce a valid forecast.",
};

type Selection = { station?: string; source?: string };
type Mode = DelhiDashboard["mode"];

function viewLink(path: string, mode: Mode, station: number) {
  return `${path}?source=${mode}&station=${station}`;
}

function Controls({ data, path }: { data: DelhiDashboard; path: string }) {
  return <form action={path} className="fields">
    <div className="field">
      <label htmlFor="delhi-source">Data source</label>
      <select id="delhi-source" name="source" defaultValue={data.mode}>
        <option value="live">Live collection</option>
        <option value="archive">Historical archive</option>
      </select>
    </div>
    <div className="field">
      <label htmlFor="delhi-station">Station</label>
      <select id="delhi-station" name="station" defaultValue={data.station}>
        {data.stations.map((station) => <option key={station.location} value={station.location}>{station.name}</option>)}
      </select>
    </div>
    <Button type="submit" variant="outline">Apply</Button>
  </form>;
}

function Network({ data, path }: { data: DelhiDashboard; path: string }) {
  const live = data.mode === "live";
  const columns = ["Station", "Observed PM2.5 (µg/m³)", "Measurement time", "Forecast PM2.5 (µg/m³)", "Forecast target"];
  if (live) columns.push("Forecast model");
  return <Panel title="Delhi monitoring stations" subtitle={live ? "Recent OpenAQ measurements and current-hour estimates" : "Measurements and forecast pairs from the final archive day"}>
    <Table columns={columns}>
      {data.stations.map((station) => <tr key={station.location}>
        <td><Link className="table-link" href={viewLink(path, data.mode, station.location)} prefetch={false} aria-current={station.location === data.station ? "true" : undefined}>{station.name}</Link></td>
        <td>{number(station.latest?.pm25, 1)}</td><td>{stamp(station.latest?.measured_at)}</td>
        <td>{number(station.forecast?.pm25, 1)}</td><td>{stamp(station.forecast?.target_at)}</td>
        {live && <td>{station.forecast
          ? `${liveModelNames[station.forecast.model] ?? station.forecast.model}${station.forecast.fallback_reason ? " (fallback)" : ""}`
          : "—"}</td>}
      </tr>)}
    </Table>
  </Panel>;
}

function ForecastPanel({ data }: { data: DelhiDashboard }) {
  const station = data.stations.find((item) => item.location === data.station);
  const live = data.mode === "live";
  const forecast = station?.forecast;
  return <Panel title="One-hour PM2.5 forecast" subtitle={`${station?.name} · µg/m³ · UTC`}>
    {live && <p className="card-body pt-0 pb-1 text-sm text-muted">Configured live model: {liveModelNames[data.model] ?? data.model}</p>}
    {data.series.length ? <>
      <figure className="figure">
        <ForecastLegend />
        <Chart kind="forecast" points={data.series} />
        <figcaption>{live
          ? "Observed hourly averages and saved live forecasts. An observation can appear before its score is finalized."
          : "Historical forecast pairs with a simulated 120-minute reporting delay."}</figcaption>
      </figure>
      {forecast && <dl className="kv mx-4 mb-4">
        <dt>Forecast</dt><dd>{number(forecast.pm25, 1)} µg/m³</dd>
        {live && <>
          <dt>Forecast model</dt><dd>{liveModelNames[forecast.model] ?? forecast.model}{forecast.fallback_reason && " (fallback)"}</dd>
          {forecast.fallback_reason && <><dt>Fallback reason</dt><dd>{fallbackReasons[forecast.fallback_reason]}</dd></>}
        </>}
        <dt>Issued at</dt><dd>{stamp(forecast.issued_at ?? forecast.origin)}</dd>
        <dt>Target hour ends</dt><dd>{stamp(forecast.target_at)}</dd>
        <dt>Input hour ends</dt><dd>{stamp(forecast.feature_hour_end)}</dd>
      </dl>}
      {live && !forecast && <Empty title="No forecast issued this hour" detail="The scheduler issues in the first five minutes of each UTC hour when eligible readings are available." />}
      <details className="card-body pt-0 text-sm">
        <summary>View plotted values</summary>
        <Table columns={["Target UTC", "Forecast (µg/m³)", "Observed (µg/m³)"]}>
          {data.series.map((row) => <tr key={row.target_at}><td>{stamp(row.target_at)}</td><td>{number(row.forecast, 1)}</td><td>{number(row.actual, 1)}</td></tr>)}
        </Table>
      </details>
    </> : <Empty title={live ? "No recent live observations" : "No archive forecast pairs"} detail={live ? liveHelp : archiveHelp} />}
  </Panel>;
}

export async function DelhiOverview({ station, source }: Selection) {
  const [result, health] = await Promise.all([getDelhi(station, source), get("/health", true)]);
  const data = result.data;
  const live = data?.mode === "live";
  const reporting = data?.stations.filter((item) => item.latest).length;
  const forecasts = data?.stations.filter((item) => item.forecast).length;
  return <div className="stack">
    {data?.mode === "live" && <LiveRefresh />}
    <section className="hero">
      <div>
        <div className="kicker"><Wind size={13} aria-hidden /> Delhi, India</div>
        <h1>System Overview</h1>
        <p>Station observations from OpenAQ and one-hour PM2.5 forecasts.</p>
        {data && <div className="mt-4"><Controls data={data} path="/" /></div>}
      </div>
    </section>
    <div className="metrics">
      <Metric title="Local API" icon={Activity} value={health.data ? "Online" : "Offline"} hint="Control Center data service" />
      <Metric title="Stations reporting" icon={MapPin} value={data ? `${reporting} / ${data.stations.length}` : "—"} hint={live ? "With a reading in the last 24 hours" : "With a reading on the final archive day"} />
      <Metric title="Forecasts available" icon={ChartColumn} value={number(forecasts)} hint={live ? "For the current issue hour" : "Stations with a forecast in the archive view"} />
      <Metric title="Data source" icon={Database} value={data ? live ? "Live" : "Archive" : "—"} hint={live ? "CPCB via OpenAQ API" : "CPCB via OpenAQ archive"} />
    </div>
    {data ? <>
      <ForecastPanel data={data} />
      <Network data={data} path="/" />
    </> : <BlockError explanation={result.error} />}
  </div>;
}

export async function DelhiData({ station, source }: Selection) {
  const result = await getDelhi(station, source);
  const data = result.data;
  const selected = data?.stations.find((item) => item.location === data.station);
  return <div className="stack">
    {data?.mode === "live" && <LiveRefresh />}
    <Heading title="Data Operations" subtitle="Inspect Delhi PM2.5 readings and OpenAQ collection status."
      control={data && <Controls data={data} path="/data" />} />
    {data ? <>
      <div className="metrics">
        <Metric title="Data source" icon={Database} value={data.mode === "live" ? "Live" : "Archive"} hint="CPCB station measurements via OpenAQ" />
        {data.mode === "live"
          ? <Metric title="Last poll window ended" icon={Clock} value={stamp(data.collection?.end_utc_exclusive)} hint={data.collection ? `${data.collection.failed_stations} stations failed in that cycle` : "No completed poll recorded"} />
          : <Metric title="Archive observations" icon={ChartColumn} value={number(data.archive_observations)} hint="Across all configured Delhi stations" />}
      </div>
      <Panel title="Recent station readings" subtitle={`${selected?.name} · up to 24 measurements`}>
        {data.readings.length ? <Table columns={["Measurement time", "PM2.5 (µg/m³)"]}>
          {data.readings.map((reading) => <tr key={reading.measured_at}><td>{stamp(reading.measured_at)}</td><td>{number(reading.pm25, 2)}</td></tr>)}
        </Table> : <Empty title="No recent readings for this station" detail={data.mode === "live" ? liveHelp : archiveHelp} />}
      </Panel>
      <Network data={data} path="/data" />
    </> : <BlockError explanation={result.error} />}
  </div>;
}

function LiveAccuracyPanel({ data }: { data: LiveAccuracy }) {
  return <Panel title="Live forecast accuracy" subtitle={`Last ${data.window_days} days · µg/m³ · grouped by model and artifact`}>
    <p className="card-body pt-0 pb-2 text-sm text-muted">
      MAE and RMSE appear after {data.minimum_pairs} matched forecasts for a model. Labels become eligible {data.label_delay_hours} hours after the target hour ends.
    </p>
    {data.models.length ? <Table columns={["Model", "Issued", "Matched", "MAE (µg/m³)", "RMSE (µg/m³)"]}>
      {data.models.map((row) => <tr key={`${row.model}:${row.artifact_sha256 ?? ""}`}>
        <td>{liveModelNames[row.model] ?? row.model}{row.artifact_sha256 && ` · ${row.artifact_sha256.slice(0, 8)}`}</td>
        <td>{number(row.issued)}</td><td>{number(row.scored)}</td>
        <td>{row.scored < data.minimum_pairs ? "Collecting pairs" : number(row.mae, 2)}</td>
        <td>{row.scored < data.minimum_pairs ? "Collecting pairs" : number(row.rmse, 2)}</td>
      </tr>)}
    </Table> : <Empty title="No saved live forecasts yet" detail="The accuracy table fills as the scheduler issues forecasts and observations arrive." />}
  </Panel>;
}

export async function DelhiModelHealth({ station, source }: Selection) {
  const result = await getDelhi(station, source);
  const data = result.data;
  const benchmark = data?.benchmark;
  return <div className="stack">
    {data?.mode === "live" && <LiveRefresh />}
    <Heading title="Model Health" subtitle="Issued Delhi forecasts, observed PM2.5, and live accuracy."
      control={data && <Controls data={data} path="/model-health" />} />
    {data ? <>
      <div>
        <Link href={`/model-health?view=comparison&station=${data.station}`} className={buttonVariants({ variant: "outline" })} prefetch={false}>Compare trained models</Link>
      </div>
      {data.live_accuracy && <LiveAccuracyPanel data={data.live_accuracy} />}
      <ForecastPanel data={data} />
      {benchmark ? <Panel title="Archive benchmark" subtitle="Scored forecast pairs under the simulated reporting delay">
        <Table columns={["Station", "Scored / usable labels", "MAE (µg/m³)", "RMSE (µg/m³)"]}>
          {benchmark.stations.map((item) => <tr key={item.station}><td><Link className="table-link" href={viewLink("/model-health", "archive", item.station)} prefetch={false}>{item.name}</Link></td>
            <td>{number(item.scored)} / {number(item.usable_labels)}</td><td>{number(item.mae, 2)}</td><td>{number(item.rmse, 2)}</td></tr>)}
        </Table>
      </Panel> : data.mode === "live" && <div>
        <Link href={viewLink("/model-health", "archive", data.station)} className={buttonVariants({ variant: "outline" })} prefetch={false}>View archive benchmark</Link>
      </div>}
    </> : <BlockError explanation={result.error} />}
  </div>;
}

export async function DelhiRegistry() {
  const result = await getDelhi(undefined, "archive");
  const benchmark = result.data?.benchmark;
  return <div className="stack">
    <Heading title="Model Registry" subtitle="Delhi forecast configuration and benchmark evidence." />
    {result.data ? <Panel title="Delhi OpenAQ persistence" subtitle={result.data.model}>
      <dl className="kv mx-4 my-4">
        <dt>Method</dt><dd>Persist the latest eligible station-hour average</dd>
        <dt>Horizon</dt><dd>One hour</dd>
        <dt>Activation</dt><dd>Direct baseline · no governed registry version</dd>
        {benchmark && <>
          <dt>Evaluation window (UTC)</dt><dd>{benchmark.target_start_utc.slice(0, 10)} to {benchmark.target_end_utc_exclusive.slice(0, 10)} (exclusive)</dd>
          <dt>Simulated reporting delay</dt><dd>{benchmark.simulated_archive_delay_minutes} minutes</dd>
          <dt>Scored forecasts</dt><dd>{number(benchmark.overall.scored)}</dd>
          <dt>MAE / RMSE (µg/m³)</dt><dd>{number(benchmark.overall.mae, 2)} / {number(benchmark.overall.rmse, 2)}</dd>
          <dt>Archive digest</dt><dd className="break-all">{benchmark.archive_sha256}</dd>
        </>}
      </dl>
      {!benchmark && <Empty title="No verified Delhi benchmark" detail="Run the Delhi archive evaluation to see the results for this snapshot." />}
    </Panel> : <BlockError explanation={result.error} />}
  </div>;
}

const modelNames: Record<string, string> = {
  persistence: "Persistence",
  seasonal_naive: "Seasonal naïve",
  autoregressive_ridge: "Autoregressive ridge",
  hist_gradient_boosting: "Histogram gradient boosting",
  spark_autoregressive_ridge: "PySpark autoregressive ridge",
};

export async function DelhiTrainingView({ station }: Pick<Selection, "station">) {
  const result = await getDelhiTraining(station);
  const data = result.data;
  if (!data) return <div className="stack">
    <Heading title="Model Comparison" subtitle="Delhi one-hour forecasts" />
    {result.error ? <BlockError explanation={result.error} />
      : <Empty title="No saved training comparison" detail="Run the Delhi training command to create a held-out benchmark." />}
    <Link className="plain-link" href="/model-health">Back to model health</Link>
  </div>;

  const selected = data.stations.find((item) => item.location === data.station);
  return <div className="stack">
    <Heading title="Model Comparison" subtitle="One-hour Delhi forecasts on the held-out December archive."
      control={<form action="/model-health" className="fields">
        <input type="hidden" name="view" value="comparison" />
        <div className="field"><label htmlFor="comparison-station">Station</label>
          <select id="comparison-station" name="station" defaultValue={data.station}>
            {data.stations.map((item) => <option key={item.location} value={item.location}>{item.name}</option>)}
          </select>
        </div>
        <Button type="submit" variant="outline">Apply</Button>
      </form>} />
    <Link className="plain-link" href={`/model-health?station=${data.station}`}>Back to model health</Link>
    <Panel title={selected?.name ?? "Selected station"} subtitle={`${modelNames[data.selected]} · µg/m³ · UTC`}>
      {data.series.length ? <>
        <figure className="figure">
          <ForecastLegend comparison />
          <Chart kind="forecast" points={data.series} />
          <figcaption>Matched pairs within 48 hours of the last scored target ({stamp(data.series.at(-1)?.target_at)}). Assumed reporting delay: {data.reporting_delay_minutes} minutes.</figcaption>
        </figure>
        <details className="card-body pt-0 text-sm">
          <summary>View plotted values</summary>
          <Table columns={["Target UTC", "Selected estimate", "Persistence", "Observed"]}>
            {data.series.map((row) => <tr key={row.target_at}><td>{stamp(row.target_at)}</td><td>{number(row.forecast, 1)}</td><td>{number(row.reference, 1)}</td><td>{number(row.actual, 1)}</td></tr>)}
          </Table>
        </details>
      </> : <Empty title="No matched pairs in the chart window" />}
    </Panel>
    <Panel title="Model accuracy" subtitle={`${data.test_start.slice(0, 10)} to ${data.test_end.slice(0, 10)} UTC (exclusive) · errors in µg/m³`}>
      <Table columns={["Model", "Validation MAE", "Test MAE", "Test RMSE", "Station test MAE", "Scored targets"]}>
        {Object.entries(data.test).map(([model, item]) => <tr key={model}>
          <td>{modelNames[model]}{model === data.selected && " · selected on validation"}</td>
          <td>{number(data.validation[model].mae, 2)}</td><td>{number(item.mae, 2)}</td><td>{number(item.rmse, 2)}</td>
          <td>{number(data.station_test[model].mae, 2)}</td><td>{number(item.n)}</td>
        </tr>)}
      </Table>
    </Panel>
  </div>;
}
