import Link from "next/link";
import { FlaskConical, TriangleAlert } from "lucide-react";
import { BlockError, Empty, Heading, Panel, State, Table } from "@/components/common";
import { RefreshQueued, SimulationForm } from "@/components/simulation-form";
import { get } from "@/lib/api";
import type { Job, Page } from "@/lib/contracts";
import { label, scalar, stamp } from "@/lib/format";

export async function SimulationPage({ selected }: { selected?: string }) {
  const jobs = await get<Page<Job>>("/v1/simulations?limit=20");
  const valid = selected && /^[a-f0-9-]{36}$/i.test(selected);
  const single = valid ? await get<Job>(`/v1/jobs/${selected}`) : null;
  const row = single?.data?.kind === "simulate" ? single.data : valid ? undefined : jobs.data?.items[0];
  const report = row?.result?.simulation;
  const found = new Set(report?.incidents.map((incident) => incident.rule));
  const pending = jobs.data?.items.some((item) => item.state === "queued" || item.state === "running")
    || row?.state === "queued" || row?.state === "running";
  return <div className="stack">
    <Heading title="Failure Simulation" subtitle="Exercise the same detection rules against deterministic fault scenarios." />
    <div className="notice"><TriangleAlert size={16} aria-hidden /><span><strong>Simulated data.</strong> Runs use isolated monitoring history. Their results never enter the Incident Center or trigger recovery.</span></div>
    <RefreshQueued active={Boolean(pending)} />
    <div className="columns equal">
      <Panel title="Run a controlled scenario" subtitle="Select an injection and reproducible seed" aside={<FlaskConical size={17} className="text-muted" aria-hidden />}><SimulationForm /></Panel>
      <Panel title="Simulation result" subtitle={row ? `${scalar(row.payload.scenario)} · seed ${scalar(row.payload.seed)}` : undefined} aside={row ? <State value={row.state} /> : undefined}>
        {single?.error ? <BlockError explanation={single.error} /> : report ? <>
          <div className="card-body pt-0"><State value="simulated" /><dl className="kv mt-3"><dt>Windows replayed</dt><dd>{report.windows}</dd><dt>Incidents emitted</dt><dd>{report.incidents.length}</dd><dt>Expected signals</dt><dd>{report.expected_rules.map((rule) => `${label(rule)} (${found.has(rule) ? "detected" : "missed"})`).join(", ")}</dd></dl></div>
          {report.incidents.length > 0 && <Table columns={["Signal", "Scope", "Severity", "Opened"]}>{report.incidents.map((incident) => <tr key={incident.id}><td>{label(incident.rule)}</td><td>{label(incident.scope)}</td><td><State value={incident.severity} /></td><td>{stamp(incident.opened_at)}</td></tr>)}</Table>}
        </> : <Empty title={row ? row.state === "failed" ? "Simulation failed" : "Waiting for a result" : "No simulation selected"} detail={row?.error_code ? label(row.error_code) : row ? "The local API worker will process the queued simulation." : "Run a scenario or select a previous run below."} />}
      </Panel>
    </div>
    <Panel title="Simulation history" subtitle="Runs are separate from operational incident history">
      {jobs.error ? <BlockError explanation={jobs.error} /> : jobs.data?.items.length ? <Table columns={["Scenario", "Seed", "State", "Detected incidents", "Queued"]}>
        {jobs.data.items.map((job) => <tr key={job.id}><td><Link href={`/simulation?job=${job.id}`} prefetch={false} className="table-link">{scalar(job.payload.scenario)}</Link></td><td>{scalar(job.payload.seed)}</td><td><State value={job.state} /></td><td>{job.result?.simulation?.incidents.length ?? "—"}</td><td>{stamp(job.created_at)}</td></tr>)}
      </Table> : <Empty title="No simulation runs yet" />}
    </Panel>
  </div>;
}
