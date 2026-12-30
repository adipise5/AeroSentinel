"use client";

import { FlaskConical } from "lucide-react";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";

export function RefreshQueued({ active }: { active: boolean }) {
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => router.refresh(), 2500);
    return () => clearInterval(id);
  }, [active, router]);
  return null;
}

export function SimulationForm() {
  const router = useRouter();
  const retry = useRef<{ signature: string; key: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const scenario = String(fields.get("scenario"));
    const seed = Number(fields.get("seed"));
    const token = String(fields.get("token")).trim();
    const signature = `${scenario}:${seed}`;
    if (!retry.current || retry.current.signature !== signature) {
      retry.current = { signature, key: crypto.randomUUID() };
    }
    setError("");
    setPending(true);
    try {
      const response = await fetch("/api/control/simulation", {
        method: "POST", headers: {
          "Content-Type": "application/json", "X-API-Key": token, "Idempotency-Key": retry.current.key,
        },
        body: JSON.stringify({ scenario, seed }),
      });
      const result = await response.json();
      if (!response.ok) { setError(result.error ?? "The job could not be queued."); return; }
      retry.current = null;
      router.push(`/simulation?job=${encodeURIComponent(result.id)}`);
      router.refresh();
    } catch {
      setError("Could not confirm the submission. Retry to reuse the request key.");
    } finally {
      const input = form.elements.namedItem("token");
      if (input instanceof HTMLInputElement) input.value = "";
      setPending(false);
    }
  }
  return <form className="card-body pt-0 grid gap-3" onSubmit={submit}>
    <label className="field">Scenario<select name="scenario" defaultValue="missing"><option value="missing">Missing feature values</option><option value="schema">Schema violations</option><option value="performance">Model degradation</option><option value="feature">Feature drift</option><option value="concept">Feature–target relationship shift</option></select></label>
    <label className="field">Seed<input name="seed" type="number" required min={0} max={9} step={1} defaultValue={0} /></label>
    <label className="field">Operator API key<input required name="token" type="password" autoComplete="off" maxLength={256} placeholder="Enter the local operator key" /></label>
    {error && <p role="alert" className="text-sm text-[#ffc0b6]">{error}</p>}
    <div><Button type="submit" disabled={pending}><FlaskConical aria-hidden />{pending ? "Queuing…" : "Run simulation"}</Button></div>
  </form>;
}
