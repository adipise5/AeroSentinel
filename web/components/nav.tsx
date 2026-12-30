"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useTransition } from "react";
import {
  Activity, ChevronRight, CircleAlert, Database, FlaskConical, House,
  Layers3, RefreshCw, RotateCcw, Wind,
} from "lucide-react";
import { Button } from "@/components/ui/button";

const routes = [
  { path: "/", label: "System Overview", icon: House },
  { path: "/data", label: "Data Operations", icon: Database },
  { path: "/model-health", label: "Model Health", icon: Activity },
  { path: "/registry", label: "Model Registry", icon: Layers3 },
  { path: "/incidents", label: "Incident Center", icon: CircleAlert },
  { path: "/recovery", label: "Recovery Center", icon: RotateCcw },
  { path: "/simulation", label: "Failure Simulation", icon: FlaskConical },
];

export function Sidebar() {
  const pathname = usePathname();
  return <aside className="sidebar">
    <Link href="/" className="brand" prefetch={false}>
      <span className="brand-mark"><Wind size={21} strokeWidth={2.5} aria-hidden /></span>
      <span><strong>AeroSentinel</strong><small>Control Center</small></span>
    </Link>
    <div className="kicker nav-label">Workspace</div>
    <nav aria-label="Control center">
      {routes.map(({ path, label, icon: Icon }) =>
        <Link key={path} href={path} prefetch={false} className="nav-link" aria-current={pathname === path ? "page" : undefined}>
          <Icon aria-hidden />{label}
        </Link>)}
    </nav>
    <div className="sidebar-footer">
      <div className="local-label"><span className="dot text-accent" />Delhi workspace</div>
      <div className="local-caption">PM2.5 forecasting</div>
    </div>
  </aside>;
}

export function Topbar() {
  const pathname = usePathname();
  const router = useRouter();
  const [pending, begin] = useTransition();
  return <header className="topbar">
    <div className="crumb"><span>Workspace</span><ChevronRight size={13} aria-hidden /><strong>{routes.find((route) => route.path === pathname)?.label ?? "Control Center"}</strong></div>
    <div className="top-actions"><span className="top-scope">UTC</span><Button variant="outline" onClick={() => begin(() => router.refresh())} disabled={pending} aria-label="Refresh dashboard"><RefreshCw className={pending ? "animate-spin" : ""} aria-hidden />Refresh</Button></div>
  </header>;
}

export function LiveRefresh() {
  const router = useRouter();
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") router.refresh();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [router]);
  return null;
}
