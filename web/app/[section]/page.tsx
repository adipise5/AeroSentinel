import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { Empty, Heading, Panel } from "@/components/common";
import { DelhiData, DelhiModelHealth, DelhiRegistry, DelhiTrainingView } from "@/components/delhi";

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
  const station = typeof query.station === "string" ? query.station : undefined;
  const source = typeof query.source === "string" ? query.source : undefined;
  switch (section) {
    case "data": return <DelhiData station={station} source={source} />;
    case "model-health": return query.view === "comparison"
      ? <DelhiTrainingView station={station} />
      : <DelhiModelHealth station={station} source={source} />;
    case "registry": return <DelhiRegistry />;
    case "incidents":
    case "recovery":
    case "simulation":
      return <div className="stack">
        <Heading title={titles[section]} subtitle="Delhi OpenAQ workspace" />
        <Panel title="Delhi model operations">
          <Empty title="Delhi workflow setup pending" detail="This view will populate when the Delhi baseline is enrolled in operational monitoring and recovery." />
        </Panel>
      </div>;
    default: notFound();
  }
}
