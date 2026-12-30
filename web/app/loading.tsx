export default function Loading() {
  return <div className="stack" aria-busy="true"><span className="sr-only" role="status">Loading control center data</span><div className="skeleton min-h-48" /> <div className="metrics">{[1, 2, 3, 4].map((id) => <div key={id} className="skeleton" />)}</div><div className="skeleton min-h-64" /></div>;
}
