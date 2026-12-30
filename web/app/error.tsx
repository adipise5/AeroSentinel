"use client";

import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";

export default function ErrorPage({ reset }: { reset: () => void }) {
  return <Card><CardHeader><div><h2>Unable to load this page</h2><p>Retry the request or check the local API.</p></div><Button onClick={reset}>Retry</Button></CardHeader></Card>;
}
