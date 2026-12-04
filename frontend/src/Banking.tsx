import { useEffect, useMemo, useRef, useState } from 'react';
import {
  api,
  fmtTime,
  money,
  type Account,
  type CustomerProfile,
  type ListResponse,
  type Notification,
  type Statement,
  type TransferResponse,
} from './api';
import { Card, ErrorAlert, useApi, type Session } from './ui';

export default function Banking({
  session,
  selectedAccountId,
  onSelectAccount,
  onExplainAccount,
}: {
  session: Session;
  selectedAccountId: string;
  onSelectAccount: (id: string) => void;
  onExplainAccount: (id: string) => void;
}) {
  // ---- Profile (KYC) ----
  const [profile, setProfile] = useState<CustomerProfile | null>(null);
  const [profileChecked, setProfileChecked] = useState(false);
  const [profileForm, setProfileForm] = useState({
    full_name: '',
    date_of_birth: '',
    phone: '',
    address: '',
  });
  const profileCreate = useApi<CustomerProfile>();

  // ---- Accounts ----
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [showOpen, setShowOpen] = useState(false);
  const [newAcctType, setNewAcctType] = useState<'SAVINGS' | 'CURRENT'>('SAVINGS');
  const openCall = useApi<Account>();
  const [copiedAcct, setCopiedAcct] = useState('');

  // ---- Move Money (Deposit / Withdraw / Transfer) ----
  const [actionTab, setActionTab] = useState<'deposit' | 'withdraw' | 'transfer'>('deposit');
  const [amount, setAmount] = useState('');
  const [desc, setDesc] = useState('');
  const [toNumber, setToNumber] = useState('');
  const [requestId, setRequestId] = useState<string>(() => crypto.randomUUID());
  const [lastTransferReq, setLastTransferReq] = useState<{
    requestId: string;
    from_account_id: string;
    to_account_number: string;
    amount: number;
    description?: string;
  } | null>(null);
  const [firstTransferRes, setFirstTransferRes] = useState<TransferResponse | null>(null);
  const [replayTransferRes, setReplayTransferRes] = useState<TransferResponse | null>(null);
  const moveCall = useApi<unknown>();
  const transferCall = useApi<TransferResponse>();
  const [actionSuccess, setActionSuccess] = useState('');

  // ---- Activity (Statement / Notifications) ----
  const [activityTab, setActivityTab] = useState<'statement' | 'notifications'>('statement');
  const [stFrom, setStFrom] = useState('');
  const [stTo, setStTo] = useState('');
  const [stDirFilter, setStDirFilter] = useState<'ALL' | 'CREDIT' | 'DEBIT'>('ALL');
  const [stSearch, setStSearch] = useState('');
  const statementCall = useApi<Statement>();
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [notifTotal, setNotifTotal] = useState(0);
  const notifCall = useApi<ListResponse<Notification>>();

  const moveCardRef = useRef<HTMLDivElement>(null);
  const activityCardRef = useRef<HTMLDivElement>(null);

  const selectedAccount = accounts.find((a) => a.account_id === selectedAccountId) ?? accounts[0] ?? null;
  const kycVerified = profile?.kyc_status === 'VERIFIED';
  const kycPending = profile?.kyc_status === 'PENDING';
  const kycRejected = profile?.kyc_status === 'REJECTED';

  const loadAll = async () => {
    setProfileChecked(false);
    const [p, a, n] = await Promise.all([
      api<CustomerProfile>('GET', '/customers/me'),
      api<ListResponse<Account>>('GET', '/accounts'),
      api<ListResponse<Notification>>('GET', '/notifications?limit=50'),
    ]);
    if (p.ok) {
      setProfile(p.body);
      if (p.body.kyc_status === 'REJECTED') {
        setProfileForm({
          full_name: p.body.full_name,
          date_of_birth: p.body.date_of_birth,
          phone: p.body.phone,
          address: p.body.address,
        });
      }
    } else {
      setProfile(null);
    }
    setProfileChecked(true);
    if (a.ok) {
      setAccounts(a.body.items);
      if (a.body.items.length > 0 && !a.body.items.some((x) => x.account_id === selectedAccountId)) {
        onSelectAccount(a.body.items[0].account_id);
      }
    } else {
      setAccounts([]);
    }
    if (n.ok) {
      setNotifications(n.body.items);
      setNotifTotal(n.body.total);
    }
  };

  useEffect(() => {
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.user.user_id]);

  const loadStatement = async (acctId: string, from = stFrom, to = stTo) => {
    if (!acctId) return;
    const q = new URLSearchParams();
    if (from) q.set('from', from);
    if (to) q.set('to', to);
    const qs = q.toString();
    await statementCall.run('GET', `/accounts/${encodeURIComponent(acctId)}/statement${qs ? '?' + qs : ''}`);
  };

  useEffect(() => {
    if (selectedAccount?.account_id) {
      void loadStatement(selectedAccount.account_id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedAccount?.account_id]);

  const refreshAccountsAndActivity = async () => {
    const [a, n] = await Promise.all([
      api<ListResponse<Account>>('GET', '/accounts'),
      api<ListResponse<Notification>>('GET', '/notifications?limit=50'),
    ]);
    if (a.ok) setAccounts(a.body.items);
    if (n.ok) {
      setNotifications(n.body.items);
      setNotifTotal(n.body.total);
    }
    if (selectedAccount?.account_id) {
      await loadStatement(selectedAccount.account_id);
    }
  };

  const createOrResubmitProfile = async () => {
    const r = await profileCreate.run('POST', '/customers', profileForm);
    if (r.ok) {
      setProfile(r.body);
      if (r.body.kyc_status === 'VERIFIED') {
        setShowOpen(true);
      } else {
        setShowOpen(false);
      }
    }
  };

  const openAccount = async () => {
    const r = await openCall.run('POST', '/accounts', { account_type: newAcctType });
    if (r.ok) {
      setShowOpen(false);
      await refreshAccountsAndActivity();
      onSelectAccount(r.body.account_id);
    }
  };

  const submitMove = async () => {
    if (!selectedAccount) return;
    setActionSuccess('');
    const body: Record<string, unknown> = { account_id: selectedAccount.account_id, amount: Number(amount) };
    if (desc.trim()) body.description = desc.trim();
    const r = await moveCall.run('POST', `/transactions/${actionTab}`, body);
    if (r.ok) {
      setActionSuccess(
        `${actionTab === 'deposit' ? 'Deposited' : 'Withdrew'} INR ${money(Number(amount))} on ${selectedAccount.account_number}.`,
      );
      setAmount('');
      setDesc('');
      await refreshAccountsAndActivity();
    }
  };

  const sendTransfer = async (
    payload: {
      requestId: string;
      from_account_id: string;
      to_account_number: string;
      amount: number;
      description?: string;
    },
    isReplayCall: boolean,
  ) => {
    setActionSuccess('');
    setLastTransferReq(payload);
    const r = await transferCall.run('POST', '/transactions/transfer', payload);
    if (r.ok) {
      const t = r.body;
      if (isReplayCall || t.idempotent_replay) {
        setReplayTransferRes(t);
      } else {
        setFirstTransferRes(t);
        setReplayTransferRes(null);
      }
      setActionSuccess(
        t.idempotent_replay
          ? `Idempotent Replay (HTTP 200): No double-debit! Balance remains INR ${money(t.from_balance_after)}.`
          : `Transferred INR ${money(t.amount)} to ${t.to_account_number}. New balance: INR ${money(t.from_balance_after)}.`,
      );
      await refreshAccountsAndActivity();
    }
  };

  const submitNewTransfer = async () => {
    if (!selectedAccount) return;
    const payload: {
      requestId: string;
      from_account_id: string;
      to_account_number: string;
      amount: number;
      description?: string;
    } = {
      requestId,
      from_account_id: selectedAccount.account_id,
      to_account_number: toNumber.trim(),
      amount: Number(amount),
    };
    if (desc.trim()) payload.description = desc.trim();
    await sendTransfer(payload, false);
  };

  const copyAccountNumber = (num: string) => {
    void navigator.clipboard?.writeText(num);
    setCopiedAcct(num);
    setTimeout(() => setCopiedAcct(''), 1500);
  };

  const quickMove = (acctId: string, tab: 'deposit' | 'withdraw' | 'transfer') => {
    onSelectAccount(acctId);
    setActionTab(tab);
    setActionSuccess('');
    moveCall.reset();
    transferCall.reset();
    moveCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  const quickStatement = (acctId: string) => {
    onSelectAccount(acctId);
    setActivityTab('statement');
    activityCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  const todayIso = new Date().toISOString().slice(0, 10);
  const amtNum = Number(amount);
  const hasValidAmt = Number.isFinite(amtNum) && amtNum > 0;
  const projectedBalance = selectedAccount
    ? actionTab === 'deposit'
      ? Number(selectedAccount.balance) + (hasValidAmt ? amtNum : 0)
      : Number(selectedAccount.balance) - (hasValidAmt ? amtNum : 0)
    : 0;
  const insufficientPreview =
    Boolean(selectedAccount) && actionTab !== 'deposit' && hasValidAmt && projectedBalance < 0;

  const otherAccounts = accounts.filter((a) => a.account_id !== selectedAccount?.account_id);

  // Statement summary & interactive client-side filtering
  const rawItems = statementCall.res?.ok ? statementCall.res.body.items : [];
  const statementStats = useMemo(() => {
    let inflow = 0;
    let outflow = 0;
    for (const item of rawItems) {
      if (item.direction === 'CREDIT') inflow += Number(item.amount);
      else outflow += Number(item.amount);
    }
    return { inflow, outflow, net: inflow - outflow };
  }, [rawItems]);

  const filteredItems = useMemo(() => {
    const q = stSearch.trim().toLowerCase();
    return rawItems.filter((item) => {
      if (stDirFilter !== 'ALL' && item.direction !== stDirFilter) return false;
      if (!q) return true;
      return (
        item.type.toLowerCase().includes(q) ||
        (item.description || '').toLowerCase().includes(q) ||
        (item.counterparty_account_number || '').toLowerCase().includes(q)
      );
    });
  }, [rawItems, stDirFilter, stSearch]);

  // Stepper state calculation
  const step1Class = !profile ? 'current' : kycRejected ? 'rejected' : 'done';
  const step2Class = !profile ? '' : kycVerified ? 'done' : kycRejected ? 'rejected' : 'current';
  const step3Class = accounts.length > 0 ? 'done' : kycVerified ? 'current' : '';

  return (
    <div className="stack">
      {/* 0. 3-Step Onboarding Progress */}
      <div className="stepper">
        <div className={`step-item ${step1Class}`}>
          <div className="step-dot">{step1Class === 'done' ? '✓' : '1'}</div>
          <div>
            <div className="step-label">Submit KYC Profile</div>
            <div className="step-sub">
              {profile ? (kycRejected ? 'Needs resubmission' : profile.full_name) : 'Enter identity details'}
            </div>
          </div>
        </div>
        <div className={`step-item ${step2Class}`}>
          <div className="step-dot">{step2Class === 'done' ? '✓' : step2Class === 'rejected' ? '!' : '2'}</div>
          <div>
            <div className="step-label">Admin Verification</div>
            <div className="step-sub">
              {!profile
                ? 'Waiting for profile'
                : kycVerified
                  ? 'Approved by Admin'
                  : kycRejected
                    ? 'Rejected — edit & resubmit'
                    : 'Pending Admin review'}
            </div>
          </div>
        </div>
        <div className={`step-item ${step3Class}`}>
          <div className="step-dot">{step3Class === 'done' ? '✓' : '3'}</div>
          <div>
            <div className="step-label">Open Account &amp; Transact</div>
            <div className="step-sub">
              {accounts.length > 0
                ? `${accounts.length} active account${accounts.length > 1 ? 's' : ''}`
                : kycVerified
                  ? 'Ready to open Savings/Current'
                  : 'Unlocks after KYC approval'}
            </div>
          </div>
        </div>
      </div>

      {/* 1. KYC Profile Onboarding / Pending / Rejected / Verified Strip */}
      {profileChecked && (!profile || kycRejected) ? (
        <Card
          title={
            kycRejected
              ? 'KYC Rejected — Update & Resubmit Profile'
              : 'Step 1: Submit Your KYC Details'
          }
          subtitle={
            kycRejected
              ? 'An administrator rejected your previous KYC submission. Review your details and resubmit for approval.'
              : 'Submit your customer profile for admin-in-the-loop verification before opening an account.'
          }
          right={
            !kycRejected ? (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() =>
                  setProfileForm({
                    full_name: 'Asha Rao',
                    date_of_birth: '1994-05-17',
                    phone: '+91 98765 43210',
                    address: '12 MG Road, Pune 411001',
                  })
                }
              >
                Fill Sample Details
              </button>
            ) : (
              <span className="badge bad">KYC REJECTED</span>
            )
          }
        >
          {kycRejected && (
            <div className="alert bad" style={{ marginTop: 0, marginBottom: 14 }}>
              Your KYC application was marked <strong>REJECTED</strong>. Correct any fields below and resubmit to re-enter the Admin queue.
            </div>
          )}
          <div className="form-row">
            <div className="field">
              <label>Full Name</label>
              <input
                placeholder="e.g. Asha Rao"
                value={profileForm.full_name}
                onChange={(e) => setProfileForm({ ...profileForm, full_name: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Date of Birth</label>
              <input
                type="date"
                value={profileForm.date_of_birth}
                onChange={(e) => setProfileForm({ ...profileForm, date_of_birth: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Phone Number</label>
              <input
                placeholder="+91 98765 43210"
                value={profileForm.phone}
                onChange={(e) => setProfileForm({ ...profileForm, phone: e.target.value })}
              />
            </div>
            <div className="field" style={{ flex: 1.5 }}>
              <label>Address</label>
              <input
                placeholder="12 MG Road, Pune 411001"
                value={profileForm.address}
                onChange={(e) => setProfileForm({ ...profileForm, address: e.target.value })}
              />
            </div>
          </div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={profileCreate.busy}
            onClick={createOrResubmitProfile}
          >
            {profileCreate.busy
              ? 'Submitting...'
              : kycRejected
                ? 'Resubmit KYC for Approval'
                : 'Submit KYC Profile'}
          </button>
          <ErrorAlert error={profileCreate.res?.error} />
        </Card>
      ) : (
        profile && (
          <div className="card" style={{ padding: '14px 18px' }}>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <div className="row">
                <span className={`badge ${kycVerified ? 'ok' : 'warn'}`}>KYC {profile.kyc_status}</span>
                <strong>{profile.full_name}</strong>
                <span className="muted small">
                  · DOB {profile.date_of_birth} · {profile.phone} · {profile.address}
                </span>
              </div>
              <button type="button" className="btn btn-sm" onClick={loadAll}>
                {kycPending ? 'Check Approval Status' : 'Refresh All'}
              </button>
            </div>
            {kycPending && (
              <div className="alert warn" style={{ marginBottom: 0 }}>
                <strong>Awaiting Admin KYC Verification:</strong> Your details are in the compliance review queue.
                Switch to the <strong>Admin</strong> tab (sign in as an admin) and click <strong>Approve</strong>, then click <strong>Check Approval Status</strong> here to unlock account creation.
              </div>
            )}
          </div>
        )
      )}

      {/* 2. Accounts Strip */}
      <Card
        title="My Accounts"
        subtitle={
          accounts.length
            ? 'Click an account card to select it, or use its quick actions for instant Deposit, Transfer, Statement, or AI insights.'
            : kycVerified
              ? 'Your KYC is verified! Open a SAVINGS or CURRENT account to get started (initial balance: INR 0.00).'
              : 'Account opening unlocks once an administrator approves your KYC profile.'
        }
        right={
          <div className="row">
            {!kycVerified && <span className="badge warn">KYC Required</span>}
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={!kycVerified}
              title={kycVerified ? 'Open a new bank account' : 'Admin must verify your KYC profile first'}
              onClick={() => setShowOpen(!showOpen)}
            >
              {showOpen ? 'Cancel' : '+ Open Account'}
            </button>
          </div>
        }
      >
        {showOpen && kycVerified && (
          <div className="alert info" style={{ marginTop: 0, marginBottom: 14 }}>
            <div className="row">
              <strong>Open New Account:</strong>
              <select
                value={newAcctType}
                onChange={(e) => setNewAcctType(e.target.value as 'SAVINGS' | 'CURRENT')}
              >
                <option value="SAVINGS">SAVINGS Account</option>
                <option value="CURRENT">CURRENT Account</option>
              </select>
              <button type="button" className="btn btn-primary btn-sm" disabled={openCall.busy} onClick={openAccount}>
                {openCall.busy ? 'Opening...' : 'Confirm Open'}
              </button>
            </div>
            <ErrorAlert error={openCall.res?.error} />
          </div>
        )}

        {accounts.length > 0 ? (
          <div className="accounts-grid">
            {accounts.map((a) => {
              const selected = selectedAccount?.account_id === a.account_id;
              return (
                <div
                  key={a.account_id}
                  role="button"
                  tabIndex={0}
                  className={`acct-card ${selected ? 'selected' : ''}`}
                  onClick={() => onSelectAccount(a.account_id)}
                  onKeyDown={(e) => e.key === 'Enter' && onSelectAccount(a.account_id)}
                >
                  <div className="row" style={{ justifyContent: 'space-between' }}>
                    <span className="acct-type">{a.account_type}</span>
                    <span className="badge ok">{a.status}</span>
                  </div>
                  <div className="row" style={{ justifyContent: 'space-between', marginTop: 4 }}>
                    <span className="acct-num">{a.account_number}</span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ padding: '2px 7px', fontSize: 11 }}
                      onClick={(e) => {
                        e.stopPropagation();
                        copyAccountNumber(a.account_number);
                      }}
                    >
                      {copiedAcct === a.account_number ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  <div className="acct-bal">
                    {a.currency} {money(a.balance)}
                  </div>
                  <div className="acct-actions">
                    <button
                      type="button"
                      className="mini-action"
                      onClick={(e) => {
                        e.stopPropagation();
                        quickMove(a.account_id, 'deposit');
                      }}
                    >
                      + Deposit
                    </button>
                    <button
                      type="button"
                      className="mini-action"
                      onClick={(e) => {
                        e.stopPropagation();
                        quickMove(a.account_id, 'transfer');
                      }}
                    >
                      Transfer
                    </button>
                    <button
                      type="button"
                      className="mini-action"
                      onClick={(e) => {
                        e.stopPropagation();
                        quickStatement(a.account_id);
                      }}
                    >
                      Statement
                    </button>
                    <button
                      type="button"
                      className="mini-action"
                      onClick={(e) => {
                        e.stopPropagation();
                        onExplainAccount(a.account_id);
                      }}
                    >
                      AI Explain
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          profileChecked && (
            <p className="muted" style={{ margin: 0 }}>
              {kycVerified
                ? 'No accounts opened yet — click "+ Open Account" above.'
                : 'Complete and verify KYC first to open your Savings or Current account.'}
            </p>
          )
        )}
      </Card>

      {/* 3. Main 2-Column Workspace: Move Money + Activity */}
      <div className="grid-2">
        {/* Left: Move Money */}
        <div ref={moveCardRef}>
          <Card
            title="Move Money"
            subtitle={
              selectedAccount
                ? `Active account: ${selectedAccount.account_number} (${selectedAccount.currency} ${money(selectedAccount.balance)})`
                : 'Open or select an account above first'
            }
            right={
              <div className="segmented">
                {(['deposit', 'withdraw', 'transfer'] as const).map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={actionTab === t ? 'active' : ''}
                    onClick={() => {
                      setActionTab(t);
                      setActionSuccess('');
                      moveCall.reset();
                      transferCall.reset();
                    }}
                  >
                    {t[0].toUpperCase() + t.slice(1)}
                  </button>
                ))}
              </div>
            }
          >
            <div className="stack">
              {actionTab === 'transfer' && (
                <div className="field">
                  <label>Destination Account Number</label>
                  <input
                    placeholder="e.g. BK0010000002"
                    value={toNumber}
                    onChange={(e) => setToNumber(e.target.value)}
                  />
                  {otherAccounts.length > 0 && (
                    <div className="row" style={{ marginTop: 4 }}>
                      <span className="small muted">Own accounts:</span>
                      {otherAccounts.map((oa) => (
                        <button
                          key={oa.account_id}
                          type="button"
                          className="chip"
                          onClick={() => setToNumber(oa.account_number)}
                        >
                          {oa.account_type}: {oa.account_number}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div className="form-row" style={{ marginBottom: 0 }}>
                <div className="field">
                  <label>Amount (INR)</label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    placeholder="e.g. 500"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Description (optional)</label>
                  <input
                    placeholder={actionTab === 'deposit' ? 'salary' : actionTab === 'transfer' ? 'rent' : 'atm'}
                    value={desc}
                    onChange={(e) => setDesc(e.target.value)}
                  />
                </div>
              </div>

              <div className="row">
                {['500', '1500', '5000'].map((preset) => (
                  <button key={preset} type="button" className="chip" onClick={() => setAmount(preset)}>
                    INR {preset}
                  </button>
                ))}
                {actionTab !== 'deposit' && selectedAccount && Number(selectedAccount.balance) > 0 && (
                  <button
                    type="button"
                    className="chip"
                    onClick={() => setAmount(String(Number(selectedAccount.balance).toFixed(2)))}
                  >
                    Full Balance ({money(selectedAccount.balance)})
                  </button>
                )}
                {actionTab === 'withdraw' && (
                  <button type="button" className="chip danger" onClick={() => setAmount('999999')}>
                    Test Overdraft (999,999)
                  </button>
                )}
              </div>

              {/* Live Before -> After Balance Preview */}
              {selectedAccount && hasValidAmt && (
                <div className={`preview-strip ${insufficientPreview ? 'bad' : ''}`}>
                  <div>
                    <span className="muted small">Current</span>
                    <div><strong>{selectedAccount.currency} {money(selectedAccount.balance)}</strong></div>
                  </div>
                  <div className={actionTab === 'deposit' ? 'credit' : 'debit'}>
                    {actionTab === 'deposit' ? '+' : '-'} {money(amtNum)}
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <span className="muted small">Projected After</span>
                    <div>
                      <strong>
                        {insufficientPreview
                          ? `Insufficient funds (-${money(Math.abs(projectedBalance))})`
                          : `${selectedAccount.currency} ${money(projectedBalance)}`}
                      </strong>
                    </div>
                  </div>
                </div>
              )}

              {actionTab === 'transfer' && (
                <div className="field">
                  <label>
                    Idempotency Key (<code>requestId</code>)
                  </label>
                  <div className="row">
                    <input
                      className="mono"
                      style={{ flex: 1, minWidth: 200 }}
                      value={requestId}
                      onChange={(e) => setRequestId(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => {
                        setRequestId(crypto.randomUUID());
                        setFirstTransferRes(null);
                        setReplayTransferRes(null);
                      }}
                    >
                      New Key
                    </button>
                  </div>
                </div>
              )}

              <div className="row">
                {actionTab !== 'transfer' ? (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={!selectedAccount || !hasValidAmt || moveCall.busy}
                    onClick={submitMove}
                  >
                    {moveCall.busy
                      ? 'Processing...'
                      : actionTab === 'deposit'
                        ? 'Deposit Funds'
                        : 'Withdraw Funds'}
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={!selectedAccount || !toNumber.trim() || !hasValidAmt || transferCall.busy}
                      onClick={submitNewTransfer}
                    >
                      {transferCall.busy ? 'Sending...' : 'Send Transfer'}
                    </button>
                    {lastTransferReq && (
                      <button
                        type="button"
                        className="btn"
                        disabled={transferCall.busy}
                        onClick={() => sendTransfer(lastTransferReq, true)}
                      >
                        Test Replay (Same requestId)
                      </button>
                    )}
                  </>
                )}
              </div>

              {actionSuccess && <div className="alert ok">{actionSuccess}</div>}
              <ErrorAlert error={actionTab === 'transfer' ? transferCall.res?.error : moveCall.res?.error} />

              {actionTab === 'transfer' && firstTransferRes && (
                <div className="replay-compare">
                  <div className="replay-box">
                    <div className="row" style={{ justifyContent: 'space-between', marginBottom: 4 }}>
                      <strong>Initial Execution</strong>
                      <span className="badge ok">idempotent_replay: false</span>
                    </div>
                    <div className="small muted mono">tx: {firstTransferRes.transaction_id}</div>
                    <div className="small">Balance after: <strong>INR {money(firstTransferRes.from_balance_after)}</strong></div>
                  </div>
                  {replayTransferRes ? (
                    <div className="replay-box replayed">
                      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 4 }}>
                        <strong>Idempotent Replay</strong>
                        <span className="badge blue">idempotent_replay: {String(replayTransferRes.idempotent_replay)}</span>
                      </div>
                      <div className="small muted mono">tx: {replayTransferRes.transaction_id}</div>
                      <div className="small">Balance after: <strong>INR {money(replayTransferRes.from_balance_after)}</strong> (unchanged)</div>
                    </div>
                  ) : (
                    <div className="replay-box">
                      <strong>Ready to Test Replay</strong>
                      <div className="small muted">
                        Click <strong>Test Replay (Same requestId)</strong> above to verify that retrying the exact same key does not debit twice.
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </Card>
        </div>

        {/* Right: Statement & Notifications */}
        <div ref={activityCardRef}>
          <Card
            title={activityTab === 'statement' ? 'Account Statement' : `Notifications (${notifTotal})`}
            subtitle={
              activityTab === 'statement'
                ? 'Filter by credit/debit, search notes, and inspect exact running balances'
                : 'Asynchronous alerts delivered via RabbitMQ'
            }
            right={
              <div className="row">
                <div className="segmented">
                  <button
                    type="button"
                    className={activityTab === 'statement' ? 'active' : ''}
                    onClick={() => setActivityTab('statement')}
                  >
                    Statement
                  </button>
                  <button
                    type="button"
                    className={activityTab === 'notifications' ? 'active' : ''}
                    onClick={() => {
                      setActivityTab('notifications');
                      void refreshAccountsAndActivity();
                    }}
                  >
                    Notifications ({notifTotal})
                  </button>
                </div>
              </div>
            }
          >
            {activityTab === 'statement' ? (
              <div className="stack">
                {selectedAccount && rawItems.length > 0 && (
                  <div className="summary-strip">
                    <div className="summary-tile">
                      <span>Total Inflow</span>
                      <strong className="credit">+INR {money(statementStats.inflow)}</strong>
                    </div>
                    <div className="summary-tile">
                      <span>Total Outflow</span>
                      <strong className="debit">-INR {money(statementStats.outflow)}</strong>
                    </div>
                    <div className="summary-tile">
                      <span>Net Change</span>
                      <strong className={statementStats.net >= 0 ? 'credit' : 'debit'}>
                        {statementStats.net >= 0 ? '+' : '-'}INR {money(Math.abs(statementStats.net))}
                      </strong>
                    </div>
                  </div>
                )}

                <div className="row" style={{ justifyContent: 'space-between' }}>
                  <div className="row">
                    <input type="date" aria-label="From date" value={stFrom} onChange={(e) => setStFrom(e.target.value)} />
                    <span className="muted small">to</span>
                    <input type="date" aria-label="To date" value={stTo} onChange={(e) => setStTo(e.target.value)} />
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={!selectedAccount || statementCall.busy}
                      onClick={() => selectedAccount && loadStatement(selectedAccount.account_id)}
                    >
                      Filter
                    </button>
                    <button
                      type="button"
                      className="chip"
                      onClick={() => {
                        setStFrom(todayIso);
                        setStTo(todayIso);
                        if (selectedAccount) void loadStatement(selectedAccount.account_id, todayIso, todayIso);
                      }}
                    >
                      Today
                    </button>
                    {(stFrom || stTo) && (
                      <button
                        type="button"
                        className="chip"
                        onClick={() => {
                          setStFrom('');
                          setStTo('');
                          if (selectedAccount) void loadStatement(selectedAccount.account_id, '', '');
                        }}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                  {selectedAccount && (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={() => onExplainAccount(selectedAccount.account_id)}
                    >
                      Explain with AI
                    </button>
                  )}
                </div>

                <div className="row" style={{ justifyContent: 'space-between' }}>
                  <div className="filter-pills">
                    {(['ALL', 'CREDIT', 'DEBIT'] as const).map((dir) => (
                      <button
                        key={dir}
                        type="button"
                        className={`filter-pill ${stDirFilter === dir ? 'active' : ''}`}
                        onClick={() => setStDirFilter(dir)}
                      >
                        {dir === 'ALL' ? `All (${rawItems.length})` : dir === 'CREDIT' ? 'Credits' : 'Debits'}
                      </button>
                    ))}
                  </div>
                  <input
                    style={{ minWidth: 210, padding: '6px 10px' }}
                    placeholder="Search description or account..."
                    value={stSearch}
                    onChange={(e) => setStSearch(e.target.value)}
                  />
                </div>

                <ErrorAlert error={statementCall.res?.error} />

                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th>Type</th>
                        <th className="num">Amount</th>
                        <th className="num">Balance</th>
                        <th>Details</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredItems.length > 0 ? (
                        filteredItems.map((t) => (
                          <tr key={t.transaction_id}>
                            <td className="small muted">{fmtTime(t.date)}</td>
                            <td>
                              <span className={`badge ${t.direction === 'CREDIT' ? 'ok' : 'warn'}`}>{t.type}</span>
                            </td>
                            <td className={`num ${t.direction === 'CREDIT' ? 'credit' : 'debit'}`}>
                              {t.direction === 'CREDIT' ? '+' : '-'}
                              {money(t.amount)}
                            </td>
                            <td className="num">{money(t.running_balance)}</td>
                            <td className="small">
                              {t.description || '-'}
                              {t.counterparty_account_number && (
                                <div className="muted mono">{t.counterparty_account_number}</div>
                              )}
                            </td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={5} className="muted">
                            {selectedAccount
                              ? rawItems.length > 0
                                ? 'No transactions match your search/type filter.'
                                : 'No completed transactions in this range.'
                              : 'Select an account to view its statement.'}
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              <div className="stack">
                <div className="row" style={{ justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={notifCall.busy}
                    onClick={refreshAccountsAndActivity}
                  >
                    Refresh Notifications
                  </button>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>When</th>
                        <th>Event</th>
                        <th>Message</th>
                      </tr>
                    </thead>
                    <tbody>
                      {notifications.length > 0 ? (
                        notifications.map((n) => (
                          <tr key={n.notification_id}>
                            <td className="small muted">{fmtTime(n.created_at)}</td>
                            <td>
                              <span className={`badge ${n.type === 'TRANSFER_RECEIVED' ? 'ok' : 'blue'}`}>{n.type}</span>
                            </td>
                            <td>
                              {n.message}
                              <div className="small muted mono">{n.correlation_id}</div>
                            </td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={3} className="muted">
                            No notifications yet.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
