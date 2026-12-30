import { get } from "@/lib/api";
import type { Ingestion } from "@/lib/contracts";

export const dynamic = "force-dynamic";

export async function GET() {
  return Response.json(await get<Ingestion>("/v1/dashboard/ingestion"), { headers: { "Cache-Control": "no-store" } });
}
