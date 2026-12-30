import "server-only";
import { readFile } from "node:fs/promises";
import { headers } from "next/headers";

export type Result<T> = { data: T; error?: never } | { data?: never; error: string };

function backend() {
  const url = new URL(process.env.AEROSENTINEL_WEB_API_URL ?? "http://127.0.0.1:8080");
  const hosts = ["127.0.0.1", "[::1]", "localhost"];
  if (process.env.AEROSENTINEL_WEB_CONTAINER_NETWORK === "1") hosts.push("api");
  if (
    url.protocol !== "http:" || !hosts.includes(url.hostname) ||
    url.username || url.password || url.pathname !== "/" || url.search || url.hash
  ) {
    throw new Error("Use a loopback API origin.");
  }
  return url.origin;
}

async function correlation() {
  const incoming = await headers();
  const output: Record<string, string> = {};
  const requestId = incoming.get("x-request-id") ?? "";
  const parent = incoming.get("traceparent") ?? "";
  if (/^[A-Za-z0-9_.:-]{1,80}$/.test(requestId)) output["X-Request-ID"] = requestId;
  if (/^00-[a-f0-9]{32}-[a-f0-9]{16}-[a-f0-9]{2}$/.test(parent)) output.traceparent = parent;
  return output;
}

export async function get<T>(path: string, publicProbe = false): Promise<Result<T>> {
  try {
    let token = "";
    if (!publicProbe) {
      try {
        token = (await readFile(
          process.env.AEROSENTINEL_WEB_VIEWER_KEY_FILE ?? "../.aerosentinel/api-keys/viewer.token",
          "utf8",
        )).trim();
      } catch {
        return { error: "The server-side viewer key is unavailable." };
      }
      if (!token) return { error: "The server-side viewer key is empty." };
    }
    const response = await fetch(backend() + path, {
      headers: { ...await correlation(), ...(token ? { "X-API-Key": token } : {}) },
      signal: AbortSignal.timeout(7500),
      cache: "no-store",
      redirect: "error",
    });
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        return { error: "The API rejected the configured viewer key." };
      }
      const envelope = await response.json().catch(() => null);
      return { error: envelope?.error?.message ?? `The API returned HTTP ${response.status}.` };
    }
    return { data: await response.json() as T };
  } catch {
    return { error: "The local API could not be reached." };
  }
}

export async function submitSimulation(body: unknown, token: string, key: string) {
  return fetch(backend() + "/v1/simulations", {
    method: "POST",
    headers: { ...await correlation(), "Content-Type": "application/json", "X-API-Key": token, "Idempotency-Key": key },
    body: JSON.stringify(body),
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(7500),
  });
}
