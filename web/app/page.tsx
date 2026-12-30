import { DelhiOverview } from "@/components/delhi";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function OverviewPage({ searchParams }: Props) {
  const { station, source } = await searchParams;
  return <DelhiOverview
    station={typeof station === "string" ? station : undefined}
    source={typeof source === "string" ? source : undefined}
  />;
}
