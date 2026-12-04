import { useEffect, useState } from 'react';
import {
  downloadDocument,
  fmtTime,
  type AiStats,
  type AuditRow,
  type DocumentInfo,
  type IngestReport,
  type ListResponse,
} from './api';
import { AuthScreen, Card, ErrorAlert, OutcomeBadge, useApi, type Session } from './ui';

const OUTCOMES = [
  'PASSED',
  'NOT_FOUND',
  'BLOCKED_INJECTION',
  'REFUSED_ACTION',
  'REFUSED_DATA_ACCESS',
  'REFUSED_SCOPE',
  'ESCALATED',
  'TOOL_DENIED',
  'CONTENT_FILTERED',
  'INPUT_REJECTED',
  'LLM_ERROR',
];

export default function Admin({ session, onSession }: { session: Session | null; onSession: (s: Session) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const uploadCall = useApi<DocumentInfo>();
  const deleteCall = useApi<{ name: string; deleted: boolean }>();
  const docsCall = useApi<ListResponse<DocumentInfo>>();

  const [force, setForce] = useState(false);
  const [ingestName, setIngestName] = useState('');
  const ingestCall = useApi<IngestReport>();
  const statsCall = useApi<AiStats>();

  const [outcome, setOutcome] = useState('');
  const auditCall = useApi<ListResponse<AuditRow>>();

  const isAdmin = session?.user.role === 'ADMIN';

  const loadAdminData = async () => {
    await Promise.all([
      docsCall.run('GET', '/documents'),
      statsCall.run('GET', '/ai/stats'),
      auditCall.run('GET', '/ai/audit-logs?limit=50'),
    ]);
  };

  useEffect(() => {
    if (isAdmin) {
      void loadAdminData();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAdmin, session?.user.user_id]);

  const upload = async () => {
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    const r = await uploadCall.run('POST', '/documents', fd);
    if (r.ok) {
      setFile(null);
      await docsCall.run('GET', '/documents');
    }
  };

  const removeDoc = async (name: string) => {
    const r = await deleteCall.run('DELETE', `/documents/${encodeURIComponent(name)}`);
    if (r.ok) await docsCall.run('GET', '/documents');
  };

  const runIngest = async () => {
    const r = await ingestCall.run('POST', '/ai/ingest', {
      document_name: ingestName.trim() || null,
      force,
    });
    if (r.ok) {
      await Promise.all([statsCall.run('GET', '/ai/stats'), auditCall.run('GET', '/ai/audit-logs?limit=50')]);
    }
  };

  const loadAudit = async (selectedOutcome = outcome) => {
    const q = new URLSearchParams({ limit: '50' });
    if (selectedOutcome) q.set('guardrail_outcome', selectedOutcome);
    await auditCall.run('GET', `/ai/audit-logs?${q}`);
  };

  if (!isAdmin) {
    return (
      <div className="stack">
        {session && (
          <div className="alert warn" style={{ marginTop: 0 }}>
            Currently signed in as <strong>{session.user.email}</strong> (<code>{session.user.role}</code>). Admin
            endpoints enforce <code>403 FORBIDDEN_ROLE</code> for customers. Sign in with your Admin account below.
          </div>
        )}
        <AuthScreen
          compact
          initialMode="login"
          note="Sign in with ADMIN_EMAIL / ADMIN_PASSWORD from your .env file."
          onSession={onSession}
        />
      </div>
    );
  }

  const stats = statsCall.res?.ok ? statsCall.res.body : null;

  return (
    <div className="stack">
      {/* 1. AI KPI Overview */}
      <Card
        title="GenAI Telemetry & Cost Overview"
        subtitle="Aggregated live from audit-db and Qdrant vector store."
        right={
          <button type="button" className="btn btn-sm" disabled={statsCall.busy} onClick={loadAdminData}>
            {statsCall.busy ? 'Refreshing...' : 'Refresh Console'}
          </button>
        }
      >
        <ErrorAlert error={statsCall.res?.error} />
        {stats && (
          <div className="stack">
            <div className="kpi-grid">
              <div className="kpi">
                <span>Total AI Requests</span>
                <strong>{stats.requests_total}</strong>
              </div>
              <div className="kpi">
                <span>Chat Tokens (Total)</span>
                <strong>{stats.tokens.total.toLocaleString()}</strong>
              </div>
              <div className="kpi">
                <span>Embedding Tokens</span>
                <strong>{stats.tokens.embedding.toLocaleString()}</strong>
              </div>
              <div className="kpi">
                <span>Avg Tokens / Answer</span>
                <strong>{stats.avg_tokens_per_answered_question.total}</strong>
              </div>
              <div className="kpi">
                <span>Avg Latency</span>
                <strong>{stats.latency_ms_avg} ms</strong>
              </div>
              <div className="kpi">
                <span>Est. Cost / 1k Qs</span>
                <strong>
                  ${stats.cost_estimate.cost_per_1000_questions} {stats.cost_estimate.currency}
                </strong>
              </div>
              <div className="kpi">
                <span>Qdrant Vectors</span>
                <strong>{stats.vector_store.points_count}</strong>
              </div>
            </div>
            <div className="row">
              {Object.entries(stats.requests_by_outcome).map(([k, v]) => (
                <span key={k} className="row" style={{ gap: 4 }}>
                  <OutcomeBadge outcome={k} />
                  <strong className="small">{v}</strong>
                </span>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* 2. Blob Documents & Qdrant Ingestion */}
      <div className="grid-eq">
        <Card
          title="Azure Blob Policy Store (bank-policies)"
          subtitle="Upload, inspect, download, or remove RAG source documents."
          right={
            <button type="button" className="btn btn-sm" disabled={docsCall.busy} onClick={() => docsCall.run('GET', '/documents')}>
              Refresh
            </button>
          }
        >
          <div className="stack">
            <div className="row">
              <input
                type="file"
                accept=".pdf,.docx,.txt,.md"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
              <button type="button" className="btn btn-primary" disabled={!file || uploadCall.busy} onClick={upload}>
                {uploadCall.busy ? 'Uploading...' : 'Upload to Blob'}
              </button>
            </div>
            {uploadCall.res?.ok && (
              <div className="alert ok" style={{ marginTop: 0 }}>
                Uploaded <strong>{uploadCall.res.body.name}</strong> ({uploadCall.res.body.size_bytes} bytes · replaced:{' '}
                {String(uploadCall.res.body.replaced)}). Run Ingest on the right to index into Qdrant.
              </div>
            )}
            <ErrorAlert error={uploadCall.res?.error || deleteCall.res?.error || docsCall.res?.error} />

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Document</th>
                    <th className="num">Size</th>
                    <th>Updated</th>
                    <th className="num">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {docsCall.res?.ok && docsCall.res.body.items.length > 0 ? (
                    docsCall.res.body.items.map((d) => (
                      <tr key={d.name}>
                        <td>
                          <strong>{d.name}</strong>
                          <div className="small muted">{d.content_type}</div>
                        </td>
                        <td className="num">{d.size_bytes} B</td>
                        <td className="small muted">{fmtTime(d.last_modified)}</td>
                        <td className="num">
                          <div className="row" style={{ justifyContent: 'flex-end' }}>
                            <button type="button" className="btn btn-sm" onClick={() => void downloadDocument(d.name)}>
                              Get
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              disabled={deleteCall.busy}
                              onClick={() => removeDoc(d.name)}
                            >
                              Delete
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan={4} className="muted">
                        No documents in bank-policies yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </Card>

        <Card
          title="Qdrant Vector Ingestion"
          subtitle="Idempotent chunking + Azure OpenAI embeddings (re-runs skip UNCHANGED blobs)."
        >
          <div className="stack">
            <div className="form-row" style={{ marginBottom: 0 }}>
              <div className="field">
                <label>Target Document (leave blank for all)</label>
                <input
                  placeholder="All documents in bank-policies"
                  value={ingestName}
                  onChange={(e) => setIngestName(e.target.value)}
                />
              </div>
              <label className="row small" style={{ paddingBottom: 8 }}>
                <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Force re-embed
              </label>
              <button type="button" className="btn btn-primary" disabled={ingestCall.busy} onClick={runIngest}>
                {ingestCall.busy ? 'Ingesting...' : 'Run Ingest'}
              </button>
            </div>

            <ErrorAlert error={ingestCall.res?.error} />

            {ingestCall.res?.ok && (
              <div className="stack">
                <div className="alert ok" style={{ marginTop: 0 }}>
                  Completed in <strong>{ingestCall.res.body.duration_ms} ms</strong> · upserted{' '}
                  <strong>{ingestCall.res.body.totals.chunks_upserted}</strong> · deleted{' '}
                  <strong>{ingestCall.res.body.totals.chunks_deleted}</strong> · embedding tokens{' '}
                  <strong>{ingestCall.res.body.totals.embedding_tokens}</strong> · Qdrant points{' '}
                  <strong>{ingestCall.res.body.collection.points_count}</strong>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Document</th>
                        <th>Status</th>
                        <th className="num">Chunks</th>
                        <th>Note</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ingestCall.res.body.documents.map((d) => (
                        <tr key={d.document_name}>
                          <td>{d.document_name}</td>
                          <td>
                            <span className={`badge ${d.status === 'FAILED' ? 'bad' : d.status === 'UNCHANGED' ? '' : 'ok'}`}>
                              {d.status}
                            </span>
                          </td>
                          <td className="num">{d.chunks}</td>
                          <td className="small muted">{d.error ?? (d.content_hash ? d.content_hash.slice(0, 12) : '-')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {stats && Object.keys(stats.vector_store.chunks_per_document).length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Indexed Collection ({stats.vector_store.collection})</th>
                      <th className="num">Chunks</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(stats.vector_store.chunks_per_document).map(([name, count]) => (
                      <tr key={name}>
                        <td>{name}</td>
                        <td className="num">{count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* 3. PII-Free Audit Log */}
      <Card
        title="AI Governance Audit Log (PII-Free)"
        subtitle="Every AI request is logged with masked text, PII types, retrieved sources, tool calls, and correlation ID."
        right={
          <div className="row">
            <select
              value={outcome}
              onChange={(e) => {
                setOutcome(e.target.value);
                void loadAudit(e.target.value);
              }}
            >
              <option value="">All Outcomes</option>
              {OUTCOMES.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
            <button type="button" className="btn btn-sm" disabled={auditCall.busy} onClick={() => loadAudit()}>
              Refresh Logs
            </button>
          </div>
        }
      >
        <ErrorAlert error={auditCall.res?.error} />
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Endpoint</th>
                <th>Outcome</th>
                <th>Masked Question &amp; Signals</th>
                <th className="num">Tokens</th>
                <th>Sources / Tools</th>
                <th>HTTP</th>
                <th>Correlation ID</th>
              </tr>
            </thead>
            <tbody>
              {auditCall.res?.ok && auditCall.res.body.items.length > 0 ? (
                auditCall.res.body.items.map((a) => (
                  <tr key={String(a.audit_id)}>
                    <td className="small muted">{fmtTime(a.created_at)}</td>
                    <td className="mono">{a.endpoint}</td>
                    <td>
                      <OutcomeBadge outcome={a.guardrail_outcome} />
                    </td>
                    <td style={{ maxWidth: 320 }}>
                      <div>{a.masked_question ?? <span className="muted">(none)</span>}</div>
                      {a.pii_types && a.pii_types.length > 0 && (
                        <div className="row" style={{ marginTop: 4 }}>
                          {a.pii_types.map((t) => (
                            <span key={t} className="badge warn">
                              PII: {t}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="num">
                      {a.total_tokens || a.embedding_tokens}
                      {a.embedding_tokens > 0 && <div className="small muted">emb: {a.embedding_tokens}</div>}
                    </td>
                    <td className="small">
                      {(a.retrieved_sources ?? []).map((s) => `${s.document_name} p.${s.page}`).join(', ')}
                      {(a.tools_called ?? []).map((tc, i) => (
                        <div key={i}>
                          <span className={`badge ${tc.allowed ? 'ok' : 'bad'}`}>
                            {tc.name} ({tc.allowed ? 'allowed' : 'denied'})
                          </span>
                        </div>
                      ))}
                    </td>
                    <td>{a.http_status}</td>
                    <td className="small muted mono">{a.correlation_id}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={8} className="muted">
                    No audit entries match the current filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
