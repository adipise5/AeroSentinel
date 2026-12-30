import Link from "next/link";
import { ArrowDownRight, ArrowUpRight, CircleAlert, GitBranch, ShieldCheck } from "lucide-react";
import { BlockError, Empty, Heading, NextPage, Panel, State, Table } from "@/components/common";
import { Signals } from "@/components/data-views";
import { Button } from "@/components/ui/button";
import { get } from "@/lib/api";
import type {
  Champion, Evidence, Experiment, Incident, Job, Page, Rejection, Release, Transition, Versions,
} from "@/lib/contracts";
import { label, scalar, stamp } from "@/lib/format";

const validId = (id?: string) => id && /^[a-zA-Z0-9_.:-]{1,100}$/.test(id);
const validDigest = (id?: string) => id && /^[a-f0-9]{64}$/.test(id);

function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function href(path: string, values: Record<string, string | number | null | undefined>) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) if (value !== null && value !== undefined && value !== "") {
    query.set(name, String(value));
  }
  return query.size ? `${path}?${query}` : path;
}

export async function RegistryPage({ version, cursor }: { version?: string; cursor?: string }) {
  const [registry, champion, evaluations] = await Promise.all([
    get<Versions>(href("/v1/models", { limit: 12, cursor: cursor?.slice(0, 512) })),
    get<Champion>("/v1/champion"), get<Page<Release>>("/v1/dashboard/releases?action=evaluate&limit=12"),
  ]);
  const described = version && /^[1-9][0-9]{0,8}$/.test(version)
    ? Number(version) : champion.data?.active.version ?? registry.data?.items[0]?.model.version;
  const experiment = described ? await get<Experiment>(`/v1/models/${described}/experiment`) : null;
  const compare = evaluations.data?.items ?? [];
  return <div className="stack">
    <Heading title="Model Registry" subtitle="Inspect registry versions, tracked experiments, and paired release evaluations." />
    <div className="columns">
      <Panel title="Versions" subtitle="MLflow registry inventory" aside={champion.data ? <State value={`Champion v${champion.data.active.version}`} tone="good" /> : undefined}>
        {registry.error ? <BlockError explanation={registry.error} /> : registry.data?.items.length ? <>
          <Table columns={["Version", "Verification", "Deployment", "Registered"]}>{registry.data.items.map((row) => <tr key={row.model.version}>
            <td><Link href={href("/registry", { version: row.model.version, cursor })} className="table-link" prefetch={false}>v{row.model.version}<ArrowUpRight size={12} aria-hidden /></Link></td>
            <td><State value={row.verified ? "verified" : row.status} /></td>
            <td>{row.model.version === champion.data?.active.version ? "Champion" : row.model.version === champion.data?.previous?.version ? "Previous" : "Registered"}</td>
            <td>{stamp(row.created_at)}</td>
          </tr>)}</Table>
          <NextPage href={registry.data.next_cursor ? href("/registry", { cursor: registry.data.next_cursor, version }) : undefined} />
        </> : <Empty title="No registered models" detail="Registered candidates appear here after lifecycle training." />}
      </Panel>

      <Panel title={described ? `Experiment · v${described}` : "Experiment metadata"} subtitle="Development metrics and training provenance" aside={<GitBranch size={16} className="text-muted" aria-hidden />}>
        {experiment?.error ? <BlockError explanation={experiment.error} /> : experiment?.data ? <div className="card-body pt-1">
          <dl className="kv">
            <dt>Algorithm</dt><dd>{label(experiment.data.model.algorithm)}</dd><dt>Horizon</dt><dd>{experiment.data.model.horizon_hours} h</dd>
            <dt>Validation MAE</dt><dd>{scalar(experiment.data.model.metadata.metrics.mae)} µg/m³</dd>
            <dt>Validation RMSE</dt><dd>{scalar(experiment.data.model.metadata.metrics.rmse)} µg/m³</dd>
            <dt>Train cutoff</dt><dd>{stamp(experiment.data.config.train_until)}</dd>
            <dt>Validation cutoff</dt><dd>{stamp(experiment.data.config.validation_until)}</dd>
            <dt>MLflow run</dt><dd className="mono text-xs">{experiment.data.model.metadata.run_id}</dd>
            <dt>Dagster run</dt><dd className="mono text-xs">{experiment.data.model.dagster_run_id}</dd>
            <dt>Dataset</dt><dd><Link className="plain-link mono" href={href("/data", { snapshot: experiment.data.model.metadata.dataset_version })} prefetch={false}>{experiment.data.model.metadata.dataset_version.slice(0, 14)}… <ArrowUpRight className="inline size-3" aria-hidden /></Link></dd>
          </dl>
        </div> : <Empty title="Select a registry version" />}
      </Panel>
    </div>
    <Panel title="Champion–challenger comparisons" subtitle="Release decisions on paired windows outside development">
      {evaluations.error ? <BlockError explanation={evaluations.error} /> : compare.length ? <Table columns={["Candidate", "Champion MAE", "Challenger MAE", "Matched", "Decision", "Incident"]}>
        {compare.map((row) => {
          const metrics = object(row.result?.overall);
          return <tr key={row.id}><td>v{scalar(row.payload.candidate)}</td><td>{scalar(metrics.champion_mae)}</td><td>{scalar(metrics.challenger_mae)}</td><td>{scalar(metrics.n, 0)}</td><td><State value={row.state} /></td><td><Link className="table-link" href={href("/incidents", { id: row.incident })} prefetch={false}>{row.incident.slice(0, 10)}…</Link></td></tr>;
        })}
      </Table> : <Empty title="No shadow evaluations recorded" detail="Layer 7 will add comparisons when a challenger is evaluated." />}
    </Panel>
  </div>;
}

export async function IncidentsPage({ id, evidence, filter, offset }: { id?: string; evidence?: string; filter?: string; offset: number }) {
  const state = ["open", "acknowledged", "resolved"].includes(filter ?? "") ? filter : undefined;
  const items = await get<Page<Incident>>(href("/v1/incidents", { state, offset, limit: 20 }));
  const chosen = validId(id) ? id : undefined;
  const [detail, chronology, proof, advice, recoveries] = chosen
    ? await Promise.all([
      get<Incident>(`/v1/incidents/${encodeURIComponent(chosen)}`),
      get<Page<Transition>>(`/v1/incidents/${encodeURIComponent(chosen)}/history?limit=40`),
      get<Evidence>(`/v1/incidents/${encodeURIComponent(chosen)}/evidence${validDigest(evidence) ? `/${evidence}` : ""}`),
      get<Page<Job>>(href("/v1/investigations", { incident: chosen, limit: 10 })),
      get<Page<Release>>(href("/v1/dashboard/releases", { incident: chosen, limit: 15 })),
    ]) : [null, null, null, null, null];
  const incident = detail?.data;
  const reports = advice?.data?.items.filter((job) => job.result?.investigation) ?? [];
  return <div className="stack">
    <Heading title="Incident Center" subtitle="Review severity, checksummed evidence, advisory findings, and recovery progress." control={<form action="/incidents" className="fields">
      <label className="field"><span className="sr-only">Incident state</span><select defaultValue={state ?? ""} name="state" aria-label="Incident state"><option value="">All states</option>{["open", "acknowledged", "resolved"].map((item) => <option key={item} value={item}>{item}</option>)}</select></label><Button type="submit" variant="outline">Filter</Button>
    </form>} />
    <Panel title="Operational incidents" subtitle="Configured monitoring history" aside={<CircleAlert size={17} className="text-muted" aria-hidden />}>
      {items.error ? <BlockError explanation={items.error} /> : items.data?.items.length ? <>
        <Table columns={["Signal", "Scope", "Severity", "State", "Opened"]}>{items.data.items.map((row) => <tr key={row.id}>
          <td><Link className="table-link" href={href("/incidents", { id: row.id, state, offset })} aria-current={row.id === chosen ? "true" : undefined} prefetch={false}>{label(row.rule)}<ArrowDownRight size={12} aria-hidden /></Link></td><td>{label(row.scope)}</td><td><State value={row.severity} /></td><td><State value={row.state} /></td><td>{stamp(row.opened_at)}</td>
        </tr>)}</Table><NextPage href={items.data.next_offset !== null ? href("/incidents", { offset: items.data.next_offset, state }) : undefined} />
      </> : <Empty title="No incidents in this view" detail="Use Failure Simulation to exercise a fault in an isolated workspace." />}
    </Panel>
    {detail?.error && <Panel title="Selected incident"><BlockError explanation={detail.error} /></Panel>}
    {incident && <>
      <div className="columns">
        <Panel title={label(incident.rule)} subtitle={`${label(incident.scope)} · Incident ${incident.id.slice(0, 12)}`} aside={<State value={incident.severity} />}>
          {chronology?.error ? <BlockError explanation={chronology.error} /> : <ol className="timeline card-body">{chronology?.data?.items.map((entry, i) => <li key={`${entry.at}-${i}`}>
            <div className="text-sm font-medium">{label(entry.state)} · {stamp(entry.at)}</div>
            <Link className="plain-link" href={href("/incidents", { id, evidence: entry.evidence_id, state, offset })} prefetch={false}>Inspect linked evidence</Link>
          </li>)}</ol>}
        </Panel>
        <Panel title="Diagnostic evidence" subtitle={proof?.data ? `Window ending ${stamp(proof.data.window_end)}` : undefined}>
          {proof?.error ? <BlockError explanation={proof.error} /> : <Signals signals={proof?.data?.signals.filter((signal) => signal.rule === incident.rule || signal.status === "breach") ?? []} empty="No matching diagnostic signals" />}
        </Panel>
      </div>
      <div className="columns equal">
        <Panel title="Agent recommendations" subtitle="Advisory reports linked to this incident">
          {advice?.error ? <BlockError explanation={advice.error} /> : reports.length ? <div className="card-body">{reports.map((row) => {
            const report = row.result!.investigation!;
            return <article key={row.id} className="list-row items-start"><div><strong>{label(report.suspected_cause)}</strong><p>{label(report.recommended_action)}</p><p>{label(report.confidence)} confidence · {stamp(row.created_at)}</p><p>{report.missing_evidence.length ? `Missing: ${report.missing_evidence.map(label).join(", ")}` : ""}</p><div className="flex flex-wrap gap-2">{report.evidence_refs.map((ref) => <Link key={`${ref.snapshot}-${ref.fact}`} href={href("/incidents", { id, evidence: ref.snapshot, state, offset })} prefetch={false} className="plain-link">{ref.fact} · {label(ref.rule)}</Link>)}</div></div><State value="Advisory" /></article>;
          })}</div> : <Empty title="No investigation report" detail="Reports submitted through the operations API appear here." />}
        </Panel>
        <Panel title="Recovery status" subtitle="Layer 7 decision ledger">
          {recoveries?.error ? <BlockError explanation={recoveries.error} /> : recoveries?.data?.items.length ? <div className="card-body pt-0">{recoveries.data.items.map((row) => <div className="list-row" key={row.id}><div><strong>{label(row.action)}</strong><p>{stamp(row.created_at)}</p></div><State value={row.state} /></div>)}</div> : <Empty title="No recovery requests" />}
        </Panel>
      </div>
    </>}
  </div>;
}

export async function RecoveryPage({ filter, offset }: { filter?: string; offset: number }) {
  const action = ["retrain", "promote", "rollback", "reject", "evaluate"].includes(filter ?? "") ? filter : undefined;
  const [canonical, jobs, rejected] = await Promise.all([
    get<Page<Release>>(href("/v1/dashboard/releases", { action, offset, limit: 20 })),
    get<Page<Job>>("/v1/training-jobs?limit=15"), get<Rejection[]>("/v1/dashboard/rejected-versions"),
  ]);
  return <div className="stack">
    <Heading title="Recovery Center" subtitle="Track retraining work and review deterministic release decisions and rollbacks." control={<form action="/recovery" className="fields"><label className="field"><span className="sr-only">Recovery action</span><select aria-label="Recovery action" name="action" defaultValue={action ?? ""}><option value="">All actions</option>{["retrain","evaluate","promote","reject","rollback"].map((item) => <option key={item} value={item}>{label(item)}</option>)}</select></label><Button variant="outline" type="submit">Filter</Button></form>} />
    <Panel title="Recovery decision ledger" subtitle="Layer 7 requests and outcomes" aside={<ShieldCheck size={17} className="text-muted" aria-hidden />}>
      {canonical.error ? <BlockError explanation={canonical.error} /> : canonical.data?.items.length ? <>
        <Table columns={["Action", "State", "Outcome", "Recorded", "Incident"]}>{canonical.data.items.map((row) => <tr key={row.id}><td>{label(row.action)}</td><td><State value={row.state} /></td><td>{scalar(row.result?.reason ?? row.result?.error_type ?? object(row.result?.active).version ?? row.result?.rejected_version)}</td><td>{stamp(row.created_at)}</td><td><Link className="table-link" href={href("/incidents", { id: row.incident })} prefetch={false}>{row.incident.slice(0, 12)}…</Link></td></tr>)}</Table>
        <NextPage href={canonical.data.next_offset !== null ? href("/recovery", { offset: canonical.data.next_offset, action }) : undefined} />
      </> : <Empty title="No recovery decisions in this view" detail="Evaluations, promotion decisions and rollbacks appear after governed requests are recorded." />}
    </Panel>
    <div className="columns equal">
      <Panel title="Retraining jobs" subtitle="Durable operations queue">
        {jobs.error ? <BlockError explanation={jobs.error} /> : jobs.data?.items.length ? <div className="card-body pt-0">{jobs.data.items.map((row) => <div className="list-row" key={row.id}><div><strong className="mono">{row.id.slice(0, 12)}</strong><p>{stamp(row.updated_at)}{row.error_code ? ` · ${label(row.error_code)}` : ""}</p></div><State value={row.result?.recovery_state ?? row.state} /></div>)}</div> : <Empty title="No retraining jobs recorded" />}
      </Panel>
      <Panel title="Rejected versions" subtitle="Canonical registry release exclusions">
        {rejected.error ? <BlockError explanation={rejected.error} /> : rejected.data?.length ? <div className="card-body pt-0">{rejected.data.map((row) => <div className="list-row" key={row.version}><div><strong>v{row.version}</strong><p className="mono">{row.request_id}</p></div><State value="rejected" /></div>)}</div> : <Empty title="No excluded versions recorded" />}
      </Panel>
    </div>
  </div>;
}
