# ADR 0011 · Local operations control center

## Interface and data access

The Next.js App Router renders operational views on the server with TypeScript contracts, Tailwind CSS, and local shadcn/ui primitives. Client-side code handles navigation, charts, refresh, and simulation submission. Route loading and error states remain separate from empty operational results. Small canvas charts avoid a charting dependency. [Next.js App Router documentation](https://nextjs.org/docs/app)

Next.js and FastAPI bind to loopback. Next.js reads the viewer key from a private server-side file and forwards a fixed set of reads to FastAPI. Credentials stay out of browser assets and URLs. The local application checks Host and checks the request Origin on mutation. The simulation form requires the operator's key and forwards it in a header without persistence. Governance inspection uses the existing ledger. Model-changing actions continue to require the existing Layer 8 API or CLI and Layer 7 approvals. [Next.js environment variable documentation](https://nextjs.org/docs/app/guides/environment-variables)

## Data provenance

The overview counts attributed forecasts written to PostgreSQL during the previous 24 hours. Forecast comparisons use a bounded sample from one model version and one checksummed Gold snapshot. A prediction is counted once per station and origin in the sample, and only matching target labels available by the snapshot cutoff contribute to MAE and RMSE. Historical records carry their replay designation. The Registry presents verified MLflow experiment metadata and later shadow evaluations from Layer 7. The Recovery Center reads canonical decisions, including requests created through the CLI.

The Data Operations page samples the existing loopback consumer exporter when configured. Throughput is calculated from the change in committed offset counters between recent samples. The first sample, a counter reset, or an unavailable exporter leaves the rate unavailable. Missing data, freshness, and drift come from persisted monitoring checks or the selected verified manifest.

## Isolated fault execution

Simulation submissions use the existing idempotent operations queue. The worker replays a fixed set of Layer 5 fault scenarios into a new temporary SQLite database, then persists a marked result on the simulation job. A simulation has synthetic inputs and calculated detector outputs. Its incidents never enter the operational history or the Layer 7 recovery path. The main queue hides simulation jobs by default, while the simulation page lists them explicitly.

## Local runtime

One Next.js process uses the existing local API and worker. The interface uses packaged fonts and a bundled illustrative photograph. It requires no asset requests to external services at runtime. The listener is intended for a single trusted local workspace.
