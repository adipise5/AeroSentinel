"use client";

import { Activity, Check, Copy, RadioTower, X } from "lucide-react";
import { useEffect, useState } from "react";
import { BlockError, Metric, Panel, State } from "@/components/common";
import type { Result } from "@/lib/api";
import type { Ingestion } from "@/lib/contracts";
import { number, stamp } from "@/lib/format";

export function IngestionReadout({ initial }: { initial: Result<Ingestion> }) {
  const [next, setNext] = useState<Result<Ingestion> | null>(null);
  const current = next ?? initial;
  useEffect(() => {
    const controller = new AbortController();
    const timer = setInterval(async () => {
      try {
        const reply = await fetch("/api/control/ingestion", { signal: controller.signal, cache: "no-store" });
        setNext(await reply.json() as Result<Ingestion>);
      } catch {
        if (!controller.signal.aborted) setNext({ error: "Could not refresh consumer metrics." });
      }
    }, 5_000);
    return () => { clearInterval(timer); controller.abort(); };
  }, []);
  const data = current.data;
  return <>
    <div className="metrics">
      <Metric title="Committed throughput" icon={Activity} value={number(data?.rate_per_second, 2)} hint={data?.rate_per_second != null ? "Records / sec between scrapes" : "Needs two recent exporter samples"} />
      <Metric title="Accepted" icon={Check} value={number(data?.counters?.accepted)} hint="Since consumer start" />
      <Metric title="Duplicates" icon={Copy} value={number(data?.counters?.duplicate)} hint="Since consumer start" />
      <Metric title="Rejected" icon={X} value={number(data?.counters?.rejected)} hint="Since consumer start" />
    </div>
    <Panel title="Stream consumer" subtitle={data?.sample_at ? `Last scrape ${stamp(data.sample_at)}` : "Offset acknowledgements from the local exporter"} aside={<State value={data?.status ?? "unavailable"} />}>
      {current.error ? <BlockError explanation={current.error} /> : <div className="card-body pt-1 flex items-center gap-2 text-sm text-muted"><RadioTower size={16} aria-hidden />
        {data?.status === "observed" ? "Counters are refreshed every five seconds." : data?.status === "unconfigured" ? "Configure the local ingestion metrics port to observe streaming." : "The configured exporter could not be read."}
      </div>}
    </Panel>
  </>;
}
