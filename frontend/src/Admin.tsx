import { useState } from 'react';
import type { AiStats, AuditRow, DocumentInfo, IngestReport, ListResponse } from './api';
import { AuthPanel, Result, Section, useApi, type Session } from './ui';

const OUTCOMES = [
  'PASSED', 'BLOCKED_INJECTION', 'REFUSED_SCOPE', 'REFUSED_ACTION', 'REFUSED_DATA_ACCESS',
  'NOT_FOUND', 'CONTENT_FILTERED', 'ESCALATED', 'TOOL_DENIED', 'LLM_ERROR', 'INPUT_REJECTED',
];

export default function Admin({ session, onSession }: { session: Session | null; onSession: (s: Session | null) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const uploadCall = useApi<DocumentInfo>();
  const docsCall = useApi<ListResponse<DocumentInfo>>();
  const [force, setForce] = useState(false);
  const [ingestName, setIngestName] = useState('');
  const ingestCall = useApi<IngestReport>();
  const statsCall = useApi<AiStats>();
  const [outcome, setOutcome] = useState('');
  const auditCall = useApi<ListResponse<AuditRow>>();

  const upload = async () => {
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    const r = await uploadCall.run('POST', '/documents', fd);
    if (r.ok) docsCall.run('GET', '/documents');
  };

  const audit = () => {
    const q = new URLSearchParams({ limit: '50' });
    if (outcome) q.set('guardrail_outcome', outcome);
    auditCall.run('GET', `/ai/audit-logs?${q}`);
  };

  return (
    <div className="grid">
      <AuthPanel session={session} onSession={onSession} allowRegister={false} />
      {session && session.user.role !== 'ADMIN' && (
        <p className="error">Logged in as {session.user.role}: admin endpoints will return 403 FORBIDDEN_ROLE.</p>
      )}

      <Section title="Policy documents">
        <div className="row">
          <input type="file" accept=".pdf,.docx,.txt,.md" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <button className="primary" disabled={!file || uploadCall.busy} onClick={upload}>Upload</button>
          <button disabled={docsCall.busy} onClick={() => docsCall.run('GET', '/documents')}>List documents</button>
        </div>
        <Result res={uploadCall.res}>
          {(d) => <p>Uploaded <strong>{d.name}</strong> ({d.size_bytes} bytes) · replaced: {String(d.replaced)}</p>}
        </Result>
        <Result res={docsCall.res}>
          {(b) => (
            <table>
              <thead><tr><th>Name</th><th className="num">Size</th><th>Type</th><th>Last modified</th></tr></thead>
              <tbody>
                {b.items.map((d) => (
                  <tr key={d.name}>
                    <td>{d.name}</td><td className="num">{d.size_bytes}</td><td>{d.content_type}</td><td>{d.last_modified}</td>
                  </tr>
                ))}
                {b.items.length === 0 && <tr><td colSpan={4} className="muted">No documents.</td></tr>}
              </tbody>
            </table>
          )}
        </Result>
      </Section>

      <Section title="Ingest into vector store">
        <div className="row">
          <input placeholder="document_name (optional, blank = all)" value={ingestName} onChange={(e) => setIngestName(e.target.value)} />
          <label><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> force</label>
          <button
            className="primary"
            disabled={ingestCall.busy}
            onClick={() => ingestCall.run('POST', '/ai/ingest', { document_name: ingestName || null, force })}
          >
            {ingestCall.busy ? 'Ingesting...' : 'Run ingest'}
          </button>
        </div>
        <Result res={ingestCall.res}>
          {(r) => (
            <>
              <p className="muted">
                {r.duration_ms} ms · documents {r.totals.documents} · upserted {r.totals.chunks_upserted} · deleted{' '}
                {r.totals.chunks_deleted} · embedding tokens {r.totals.embedding_tokens} · collection {r.collection.name} (
                {r.collection.points_count} points)
              </p>
              <table>
                <thead><tr><th>Document</th><th>Status</th><th className="num">Chunks</th><th>Hash</th><th>Error</th></tr></thead>
                <tbody>
                  {r.documents.map((d) => (
                    <tr key={d.document_name}>
                      <td>{d.document_name}</td><td><span className="badge">{d.status}</span></td>
                      <td className="num">{d.chunks}</td><td className="muted">{(d.content_hash ?? '').slice(0, 12)}</td>
                      <td className="warn">{d.error ?? ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Result>
      </Section>

      <Section title="AI stats">
        <button disabled={statsCall.busy} onClick={() => statsCall.run('GET', '/ai/stats')}>Load stats</button>
        <Result res={statsCall.res}>
          {(s) => (
            <>
              <div className="stats">
                <div><span>Requests</span><strong>{s.requests_total}</strong></div>
                <div><span>Tokens (total)</span><strong>{s.tokens.total}</strong></div>
                <div><span>Embedding tokens</span><strong>{s.tokens.embedding}</strong></div>
                <div><span>Avg tokens / answer</span><strong>{s.avg_tokens_per_answered_question.total}</strong></div>
                <div><span>Avg latency</span><strong>{s.latency_ms_avg} ms</strong></div>
                <div>
                  <span>Cost / 1,000 questions</span>
                  <strong>{s.cost_estimate.cost_per_1000_questions} {s.cost_estimate.currency}</strong>
                </div>
              </div>
              <p className="muted">
                prompt {s.tokens.prompt} · completion {s.tokens.completion} · outcomes:{' '}
                {Object.entries(s.requests_by_outcome).map(([k, v]) => `${k}=${v}`).join(', ') || 'none'}
              </p>
              <table>
                <thead><tr><th>Document ({s.vector_store.collection}, {s.vector_store.points_count} points)</th><th className="num">Chunks</th></tr></thead>
                <tbody>
                  {Object.entries(s.vector_store.chunks_per_document).map(([name, n]) => (
                    <tr key={name}><td>{name}</td><td className="num">{n}</td></tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Result>
      </Section>

      <Section title="AI audit log">
        <div className="row">
          <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">all outcomes</option>
            {OUTCOMES.map((o) => <option key={o}>{o}</option>)}
          </select>
          <button disabled={auditCall.busy} onClick={audit}>Load audit logs</button>
        </div>
        <Result res={auditCall.res}>
          {(b) => (
            <div className="scroll">
              <p className="muted">{b.total} rows total</p>
              <table>
                <thead>
                  <tr><th>When</th><th>Endpoint</th><th>Outcome</th><th>Masked question</th><th className="num">Tokens</th><th>Sources</th><th>HTTP</th><th>correlation_id</th></tr>
                </thead>
                <tbody>
                  {b.items.map((a) => (
                    <tr key={a.audit_id}>
                      <td>{a.created_at}</td><td>{a.endpoint}</td><td><span className="badge">{a.guardrail_outcome}</span></td>
                      <td>{a.masked_question ?? ''}</td><td className="num">{a.total_tokens}</td>
                      <td>{(a.retrieved_sources ?? []).map((s) => `${s.document_name} p${s.page}`).join(', ')}</td>
                      <td>{a.http_status}</td><td className="muted">{a.correlation_id}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Result>
      </Section>
    </div>
  );
}
