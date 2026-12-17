export default function App() {
  return (
    <main className="console">
      <header className="topbar">
        <a className="brand" href="/" aria-label="AccessGate home">
          <span className="brand-mark" aria-hidden="true">A</span>
          <span>AccessGate</span>
        </a>
        <span className="environment"><span />Workspace</span>
      </header>

      <section className="intro" aria-labelledby="page-title">
        <p className="eyebrow">DATA SPACE / ACCESS CONTROL</p>
        <h1 id="page-title">Access, with intent.</h1>
        <p className="description">A clear view of requests to your data space.</p>
      </section>

      <section className="empty-state" aria-label="Access requests">
        <div className="empty-icon" aria-hidden="true">↗</div>
        <div>
          <h2>Requests will appear here</h2>
          <p>There are no access requests to review yet.</p>
        </div>
      </section>
    </main>
  );
}
