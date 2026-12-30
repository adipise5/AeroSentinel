import type { Metadata } from "next";
import "@fontsource-variable/inter";
import "@/app/globals.css";
import { Sidebar, Topbar } from "@/components/nav";

export const metadata: Metadata = {
  title: { default: "AeroSentinel | Control Center", template: "%s | AeroSentinel" },
  description: "Local Delhi air-quality observations and one-hour PM2.5 forecasts.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en">
    <body>
      <a href="#content" className="sr-only focus:not-sr-only">Skip to content</a>
      <div className="shell"><Sidebar /><div className="min-w-0"><Topbar /><main id="content" className="content">{children}</main></div></div>
    </body>
  </html>;
}
