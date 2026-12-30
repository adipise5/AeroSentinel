import Link from "next/link";
import { Activity, ArrowRight, ChartColumn, ChevronRight, CircleAlert, Cpu, Radio, Wind } from "lucide-react";
import { get } from "@/lib/api";
import type { Champion, Evaluation, Incident, Ingestion, Overview, Page } from "@/lib/contracts";
import { label, number, stamp } from "@/lib/format";
import { BlockError, Empty, Metric, Panel, State, Table } from "@/components/common";
import { Chart, ForecastLegend } from "@/components/charts";
import { buttonVariants } from "@/components/ui/button";

export const dynamic = "force-dynamic";

export default async function OverviewPage() {
  const [health, ready, summary, model, prediction, incidents, ingest] = await Promise.all([
    get("/health", true), get("/ready", true), get<Overview>("/v1/dashboard/overview"),
    get<Champion>("/v1/champion"), get<Evaluation>("/v1/dashboard/model-health?limit=65"),
    get<Page<Incident>>("/v1/incidents?limit=5"), get<Ingestion>("/v1/dashboard/ingestion"),
  ]);
  const data = summary.data;
  const champion = model.data;
  const series = prediction.data?.rows ?? [];
  const chartStation = series.at(-1)?.station;
  const matched = prediction.data?.total.matched;
  const stations = series.filter((row) => row.station === chartStation);
  return <div className="stack">
    <section className="hero">
      <div>
        <div className="kicker"><Wind size={13} aria-hidden /> PM2.5 monitoring</div>
        <h1>System Overview</h1>
        <p>Monitor pipeline health, forecast quality, and operational incidents.</p>
        <Link href="/model-health" prefetch={false} className={`hero-action ${buttonVariants({ variant: "default" })}`}>View model health<ArrowRight aria-hidden /></Link>
      </div>
    </section>

    <div className="metrics">
      <Metric title="System health" icon={Activity} value={ready.data ? "Ready" : health.data ? "Degraded" : "Offline"} hint={ready.data ? "API and model readiness passed" : health.data ? "Readiness check pending or failed" : "API health probe failed"} />
      <Metric title="Active model" icon={Cpu} value={champion ? `v${champion.active.version}` : "—"} hint={champion?.model ?? "Deployment pointer unavailable"} />
      <Metric title="Predictions served" icon={ChartColumn} value={number(data?.predictions_24h)} hint="Over the last 24 hours" />
      <Metric title="Active incidents" icon={CircleAlert} value={data?.monitor_configured ? number(data.open_incidents) : "—"} hint={data?.monitor_configured ? `${number(data.critical_incidents)} critical` : "Monitoring history unavailable"} />
    </div>

    <div className="columns">
      <Panel title="Forecast performance" subtitle={chartStation ? `${label(chartStation)} · µg/m³` : "Observed versus forecast PM2.5"} aside={<Link className="plain-link whitespace-nowrap" href="/model-health" prefetch={false}>Details <ChevronRight className="inline size-3" aria-hidden /></Link>}>
        {prediction.error ? <BlockError explanation={prediction.error} /> : stations.length ? <figure className="figure">
          <div className="mb-2"><ForecastLegend /></div><Chart kind="forecast" points={stations} /><figcaption>{number(matched)} matched labels across the latest snapshot sample{prediction.data?.availability === "historical-replay" ? " · Historical replay" : ""}</figcaption>
        </figure> : <Empty title="No forecasts recorded" detail="Forecasts from the operations API appear here as soon as they are recorded." />}
      </Panel>

      <Panel title="Service health" subtitle="Local API and pipeline checks" aside={<Radio size={17} className="text-muted" aria-hidden />}>
        <div className="px-4 pb-3">
          <div className="list-row"><div><strong>Operations API</strong><p>Liveness probe</p></div><State value={health.data ? "healthy" : "unavailable"} /></div>
          <div className="list-row"><div><strong>Model serving</strong><p>Governed model and feature store</p></div><State value={ready.data ? "ready" : "unavailable"} /></div>
          <div className="list-row"><div><strong>Stream consumer</strong><p>Redpanda offset metrics</p></div><State value={ingest.data?.status ?? "unavailable"} /></div>
          <div className="list-row"><div><strong>Monitoring history</strong><p>Incident evidence store</p></div><State value={data?.monitor_configured ? "observed" : "unconfigured"} /></div>
        </div>
      </Panel>
    </div>

    <div className="columns">
      <Panel title="Recent incidents" subtitle="Latest records in monitoring history" aside={<Link className="plain-link whitespace-nowrap" href="/incidents" prefetch={false}>View all <ChevronRight className="inline size-3" aria-hidden /></Link>}>
        {incidents.error ? <BlockError explanation={incidents.error} /> : incidents.data?.items.length ? <Table columns={["Signal", "Severity", "State", "Opened"]}>
          {incidents.data.items.map((item) => <tr key={item.id}><td><Link className="table-link" href={`/incidents?id=${item.id}`} prefetch={false}>{label(item.rule)}</Link></td><td><State value={item.severity} /></td><td><State value={item.state} /></td><td>{stamp(item.opened_at)}</td></tr>)}
        </Table> : <Empty title="No incidents recorded" detail="Incident alerts and evidence appear here after the monitor runs." />}
      </Panel>
      <Panel title="Prediction volume" subtitle="API predictions per hour · UTC">
        {summary.error ? <BlockError explanation={summary.error} /> : data && data.predictions_24h > 0 ? <figure className="figure"><Chart kind="volume" buckets={data.prediction_buckets} start={data.start} /></figure> : <Empty title="No predictions in this window" detail="The API has recorded no forecasts in the last 24 hours." />}
      </Panel>
    </div>
  </div>;
}
