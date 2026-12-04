import { Fragment, useEffect, useMemo, useState } from 'react';
import {
  api,
  downloadDocument,
  fmtTime,
  type AiStats,
  type AuditRow,
  type CustomerProfile,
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

const KYC_TABS: { key: 'PENDING' | 'VERIFIED' | 'REJECTED' | ''; label: string }[] = [
  { key: 'PENDING', label: 'Pending Review' },
  { key: 'VERIFIED', label: 'Verified' },
  { key: 'REJECTED', label: 'Rejected' },
  { key: '', label: 'All Customers' },
];

export default function Admin({ session, onSession }: { session: Session | null; onSession: (s: Session) => void }) {
  // ---- KYC Verification Queue ----
  const [kycFilter, setKycFilter] = useState<'PENDING' | 'VERIFIED' | 'REJECTED' | ''>('PENDING');
  const [kycSearch, setKycSearch] = useState('');
  const [pendingTotal, setPendingTotal] = useState(0);
  const [kycActionId, setKycActionId] = useState('');
  const [kycSuccess, setKycSuccess] = useState('');
  const kycQueueCall = useApi<ListResponse<CustomerProfile>>();
  const kycDecisionCall = useApi<CustomerProfile>();

  // ---- Blob & Vector Ingestion ----
  const [file, setFile] = useState<File | null>(null);
  const uploadCall = useApi<DocumentInfo>();
  const deleteCall = useApi<{ name: string; deleted: boolean }>();
  const docsCall = useApi<ListResponse<DocumentInfo>>();

  const [force, setForce] = useState(false);
  const [ingestName, setIngestName] = useState('');
  const ingestCall = useApi<IngestReport>();
  const statsCall = useApi<AiStats>();

  // ---- AI Audit Log ----
  const [outcome, setOutcome] = useState('');
  const [auditSearch, setAuditSearch] = useState('');
  const [expandedAuditId, setExpandedAuditId] = useState<string>('');
  const auditCall = useApi<ListResponse<AuditRow>>();

  const isAdmin = session?.user.role === 'ADMIN';

  const loadKycQueue = async (status: 'PENDING' | 'VERIFIED' | 'REJECTED' | '' = kycFilter) => {
    const q = new URLSearchParams({ limit: '100' });
    if (status) q.set('status', status);
    const [queueRes, pendingRes] = await Promise.all([
      kycQueueCall.run('GET', `/customers?${q}`),
      api<ListResponse<CustomerProfile>>('GET', '/customers?status=PENDING&limit=1'),
    ]);
    if (pendingRes.ok) {
      setPendingTotal(pendingRes.body.total);
    } else if (status === 'PENDING' && queueRes.ok) {
      setPendingTotal(queueRes.body.total);
    }
  };

  const loadAdminData = async () => {
    await Promise.all([
      loadKycQueue(kycFilter),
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

  const decideKyc = async (customer: CustomerProfile, status: 'VERIFIED' | 'REJECTED') => {
    setKycSuccess('');
    setKycActionId(customer.customer_id);
    try {
      const r = await kycDecisionCall.run('POST', `/customers/${encodeURIComponent(customer.customer_id)}/kyc`, {
        status,
      });
      if (r.ok) {
        setKycSuccess(`${customer.full_name} marked ${r.body.kyc_status}.`);
        await loadKycQueue(kycFilter);
      }
    } finally {
      setKycActionId('');
    }
  };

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

  const rawCustomers = kycQueueCall.res?.ok ? kycQueueCall.res.body.items : [];
  const filteredCustomers = useMemo(() => {
    const q = kycSearch.trim().toLowerCase();
    if (!q) return rawCustomers;
    return rawCustomers.filter(
      (c) =>
        c.full_name.toLowerCase().includes(q) ||
        c.phone.toLowerCase().includes(q) ||
        c.address.toLowerCase().includes(q) ||
        c.customer_id.toLowerCase().includes(q),
    );
  }, [rawCustomers, kycSearch]);

  const rawAudits = auditCall.res?.ok ? auditCall.res.body.items : [];
  const filteredAudits = useMemo(() => {
    const q = auditSearch.trim().toLowerCase();
    if (!q) return rawAudits;
    return rawAudits.filter(
      (a) =>
        a.correlation_id.toLowerCase().includes(q) ||
        (a.masked_question || '').toLowerCase().includes(q) ||
        a.endpoint.toLowerCase().includes(q) ||
        a.guardrail_outcome.toLowerCase().includes(q),
    );
  }, [rawAudits, auditSearch]);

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
          note="Sign in with ADMIN_EMAIL / ADMIN_PASSWORD to verify customer KYC queues, manage policies, and audit AI logs."
          onSession={onSession}
        />
      </div>
    );
  }

  const stats = statsCall.res?.ok ? statsCall.res.body : null;
  const maxChunks = stats
    ? Math.max(1, ...Object.values(stats.vector_store.chunks_per_document))
    : 1;

  return (
    <div className="stack">
      {/* 1. Admin KYC Verification Queue */}
      <Card
        title="KYC Verification Queue"
        subtitle="Review customer identity submissions before allowing bank account creation."
        right={
          <div className="row">
            <span className={`badge ${pendingTotal > 0 ? 'warn' : 'ok'}`}>
              {pendingTotal} Pending
            </span>
            <button
              type="button"
              className="btn btn-sm"
              disabled={kycQueueCall.busy}
              onClick={() => loadKycQueue(kycFilter)}
            >
              {kycQueueCall.busy ? 'Refreshing...' : 'Refresh Queue'}
            </button>
          </div>
        }
      >
        <div className="stack">
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <div className="filter-pills">
              {KYC_TABS.map((t) => (
                <button
                  key={t.label}
                  type="button"
                  className={`filter-pill ${kycFilter === t.key ? 'active' : ''}`}
                  onClick={() => {
                    setKycFilter(t.key);
                    void loadKycQueue(t.key);
                  }}
                >
                  {t.label}
                  {t.key === 'PENDING' ? ` (${pendingTotal})` : ''}
                </button>
              ))}
            </div>
            <input
              style={{ minWidth: 230, padding: '6px 10px' }}
              placeholder="Search name, phone, address..."
              value={kycSearch}
              onChange={(e) => setKycSearch(e.target.value)}
            />
          </div>

          {kycSuccess && <div className="alert ok" style={{ marginTop: 0 }}>{kycSuccess}</div>}
          <ErrorAlert error={kycQueueCall.res?.error || kycDecisionCall.res?.error} />

          {filteredCustomers.length > 0 ? (
            <div className="kyc-list">
              {filteredCustomers.map((c) => {
                const badgeCls = c.kyc_status === 'VERIFIED' ? 'ok' : c.kyc_status === 'REJECTED' ? 'bad' : 'warn';
                const busyThis = kycActionId === c.customer_id;
                return (
                  <div key={c.customer_id} className={`kyc-row ${c.kyc_status === 'PENDING' ? 'pending' : ''}`}>
                    <div>
                      <div className="row" style={{ marginBottom: 3 }}>
                        <strong>{c.full_name}</strong>
                        <span className={`badge ${badgeCls}`}>{c.kyc_status}</span>
                        <span className="small muted mono">{c.customer_id}</span>
                      </div>
                      <div className="small muted">
                        DOB: <strong>{c.date_of_birth}</strong> · Phone: <strong>{c.phone}</strong> · Address:{' '}
                        <strong>{c.address}</strong>
                      </div>
                      <div className="small muted">Submitted {fmtTime(c.created_at)}</div>
                    </div>
                    <div className="row">
                      {c.kyc_status !== 'VERIFIED' && (
                        <button
                          type="button"
                          className="btn btn-ok btn-sm"
                          disabled={busyThis || kycDecisionCall.busy}
                          onClick={() => decideKyc(c, 'VERIFIED')}
                        >
                          {busyThis ? 'Saving...' : 'Approve KYC'}
                        </button>
                      )}
                      {c.kyc_status !== 'REJECTED' && (
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={busyThis || kycDecisionCall.busy}
                          onClick={() => decideKyc(c, 'REJECTED')}
                        >
                          Reject
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="muted" style={{ margin: 0 }}>
              {kycFilter === 'PENDING'
                ? 'No pending KYC applications waiting right now.'
                : 'No customer profiles match the current filter.'}
            </p>
          )}
        </div>
      </Card>

      {/* 2. AI Telemetry & Cost Overview */}
      <Card
        title="GenAI Telemetry & Cost Overview"
        subtitle="Aggregated live from audit-db and Qdrant vector store. Click an outcome badge to filter the audit log below."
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
                <span>Pending KYC</span>
                <strong>{pendingTotal}</strong>
              </div>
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
                <button
                  key={k}
                  type="button"
                  className="chip"
                  onClick={() => {
                    setOutcome(k);
                    void loadAudit(k);
                  }}
                >
                  <OutcomeBadge outcome={k} />
                  <strong>{v}</strong>
                </button>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* 3. Blob Documents & Qdrant Ingestion */}
      <div className="grid-eq">
        <Card
          title="Azure Blob Policy Store (bank-policies)"
          subtitle="Upload, inspect, download, stage for ingest, or remove RAG source documents."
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
                            <button
                              type="button"
                              className="btn btn-sm"
                              title="Target this document for ingest"
                              onClick={() => setIngestName(d.name)}
                            >
                              Stage
                            </button>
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
                      <th style={{ width: '42%' }}>Distribution</th>
                      <th className="num">Chunks</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(stats.vector_store.chunks_per_document).map(([name, count]) => {
                      const pct = Math.max(4, Math.round((count / maxChunks) * 100));
                      return (
                        <tr key={name}>
                          <td>{name}</td>
                          <td>
                            <div className="progress-track">
                              <div className="progress-fill" style={{ width: `${pct}%` }} />
                            </div>
                          </td>
                          <td className="num">{count}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* 4. PII-Free Audit Log */}
      <Card
        title="AI Governance Audit Log (PII-Free)"
        subtitle="Click any row to inspect full prompt template, model deployment, latency, and retrieved chunk scores."
        right={
          <div className="row">
            <input
              style={{ minWidth: 220, padding: '6px 10px' }}
              placeholder="Search correlation ID or question..."
              value={auditSearch}
              onChange={(e) => setAuditSearch(e.target.value)}
            />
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
              {filteredAudits.length > 0 ? (
                filteredAudits.map((a) => {
                  const id = String(a.audit_id);
                  const expanded = expandedAuditId === id;
                  return (
                    <Fragment key={id}>
                      <tr
                        style={{ cursor: 'pointer' }}
                        onClick={() => setExpandedAuditId(expanded ? '' : id)}
                      >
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
                      {expanded && (
                        <tr>
                          <td colSpan={8} style={{ background: 'var(--surface-subtle)' }}>
                            <div className="row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
                              <span className="small">
                                Role: <strong>{a.user_role || '-'}</strong> · Model:{' '}
                                <code>{a.model_deployment || '-'}</code> · Template:{' '}
                                <code>{a.prompt_template || '-'}</code> · Latency:{' '}
                                <strong>{a.latency_ms} ms</strong> · Confidence:{' '}
                                <strong>{a.confidence != null ? `${Math.round(a.confidence * 100)}%` : '-'}</strong>
                                {a.error_code ? ` · Error: ${a.error_code}` : ''}
                              </span>
                              <span className="small muted mono">user_id: {a.user_id || '-'}</span>
                            </div>
                            {a.retrieved_sources && a.retrieved_sources.length > 0 && (
                              <div className="sources-row">
                                {a.retrieved_sources.map((s) => (
                                  <span key={s.chunk_id} className="source-pill">
                                    <strong>{s.document_name}</strong> p.{s.page}{' '}
                                    <span className="badge">{s.score.toFixed(3)}</span>
                                  </span>
                                ))}
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })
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
