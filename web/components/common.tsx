import type { ReactNode } from "react";
import Link from "next/link";
import { CircleAlert, Inbox, type LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { buttonVariants } from "@/components/ui/button";
import { label } from "@/lib/format";

export function Heading({ title, subtitle, control }: { title: string; subtitle: string; control?: ReactNode }) {
  return <div className="page-heading"><div><h1>{title}</h1><p>{subtitle}</p></div>{control}</div>;
}

export function Panel({ title, subtitle, aside, children }: { title: string; subtitle?: string; aside?: ReactNode; children: ReactNode }) {
  return <Card><CardHeader><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{aside}</CardHeader>{children}</Card>;
}

export function Metric({ title, icon: Icon, value, hint }: { title: string; icon: LucideIcon; value: ReactNode; hint: string }) {
  return <Card className="metric"><div className="metric-top">{title}<span className="metric-icon"><Icon size={15} aria-hidden /></span></div><div className="metric-value">{value}</div><div className="metric-hint">{hint}</div></Card>;
}

export function State({ value, tone }: { value: string; tone?: "good" | "warn" | "bad" | "neutral" }) {
  const color = tone ?? (
    ["healthy", "ready", "completed", "succeeded", "verified", "resolved", "observed"].includes(value.toLowerCase()) ? "good" :
    ["breach", "critical", "failed", "rejected", "unavailable"].includes(value.toLowerCase()) ? "bad" :
    ["warning", "open", "awaiting_approval", "running", "simulated"].includes(value.toLowerCase()) ? "warn" : "neutral"
  );
  return <Badge className={color}><span className="dot" />{label(value)}</Badge>;
}

export function Empty({ title, detail, error = false }: { title: string; detail?: string; error?: boolean }) {
  const Icon = error ? CircleAlert : Inbox;
  return <div className={`empty ${error ? "danger" : ""}`} role={error ? "status" : undefined}><Icon size={20} aria-hidden /><strong>{title}</strong>{detail && <p>{detail}</p>}</div>;
}

export function BlockError({ explanation }: { explanation?: string }) {
  return explanation ? <Empty title="Data unavailable" detail={explanation} error /> : null;
}

export function Table({ columns, children }: { columns: string[]; children: ReactNode }) {
  return <div className="table-scroll"><table><thead><tr>{columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}

export function NextPage({ href }: { href?: string }) {
  return href ? <div className="card-body"><Link href={href} prefetch={false} className={buttonVariants({ variant: "outline" })}>Next page</Link></div> : null;
}
