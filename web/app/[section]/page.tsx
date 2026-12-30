import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { DataPage, ModelHealthPage } from "@/components/data-views";
import { IncidentsPage, RecoveryPage, RegistryPage } from "@/components/operations";
import { SimulationPage } from "@/components/simulation-page";

export const dynamic = "force-dynamic";
const titles: Record<string, string> = {
  data: "Data Operations", "model-health": "Model Health", registry: "Model Registry",
  incidents: "Incident Center", recovery: "Recovery Center", simulation: "Failure Simulation",
};
type Props = { params: Promise<{ section: string }>; searchParams: Promise<Record<string, string | string[] | undefined>> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { section } = await params;
  return { title: titles[section] ?? "Control Center" };
}

export default async function Section({ params, searchParams }: Props) {
  const { section } = await params;
  const query = await searchParams;
  const value = (key: string) => typeof query[key] === "string" ? query[key] : undefined;
  const offset = Math.max(0, Math.min(100000, Number.parseInt(value("offset") ?? "0", 10) || 0));
  switch (section) {
    case "data": return <DataPage snapshot={value("snapshot")} />;
    case "model-health": return <ModelHealthPage station={value("station")} />;
    case "registry": return <RegistryPage version={value("version")} cursor={value("cursor")} />;
    case "incidents": return <IncidentsPage id={value("id")} evidence={value("evidence")} filter={value("state")} offset={offset} />;
    case "recovery": return <RecoveryPage filter={value("action")} offset={offset} />;
    case "simulation": return <SimulationPage selected={value("job")} />;
    default: notFound();
  }
}
