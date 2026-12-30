import { submitSimulation } from "@/lib/api";

const scenarios = new Set(["missing", "schema", "performance", "feature", "concept"]);

export async function POST(request: Request) {
  const token = request.headers.get("X-API-Key");
  const key = request.headers.get("Idempotency-Key");
  if (!token || token.length > 256 || !key || !/^[a-zA-Z0-9_.:-]{8,128}$/.test(key)) {
    return Response.json({ error: "An operator API key and idempotency key are required." }, { status: 400 });
  }
  const length = Number(request.headers.get("Content-Length"));
  if (length > 4096) return Response.json({ error: "Simulation request is too large." }, { status: 413 });
  const body = await request.json().catch(() => null);
  if (!body || !scenarios.has(body.scenario) || !Number.isInteger(body.seed) || body.seed < 0 || body.seed > 9) {
    return Response.json({ error: "Select a valid scenario and seed." }, { status: 422 });
  }
  try {
    const result = await submitSimulation({ scenario: body.scenario, seed: body.seed }, token, key);
    const payload = await result.json();
    return result.ok
      ? Response.json({ id: payload.id }, { status: result.status, headers: { "Cache-Control": "no-store" } })
      : Response.json({ error: payload.error?.message ?? "Simulation could not be queued." }, { status: result.status });
  } catch {
    return Response.json({ error: "The local operations API could not be reached." }, { status: 503 });
  }
}
