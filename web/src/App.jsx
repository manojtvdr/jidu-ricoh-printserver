import React, { useEffect, useState, useRef } from 'react';

const PAPER_SIZES = ['A4', 'Letter', 'Legal', 'A5', 'A6', 'B5', 'Executive'];
const ALLOWED_EXT = '.pdf,.png,.jpg,.jpeg,.txt';

function StatusBadge({ state }) {
  const labels = {
    idle: 'Ready',
    printing: 'Printing',
    offline: 'Offline',
    demo: 'Demo Mode',
    unknown: 'Checking…',
  };
  return <span className={`badge badge-${state || 'unknown'}`}>{labels[state] || state}</span>;
}

export default function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem('print_token') || '');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loggingIn, setLoggingIn] = useState(false);

  const [status, setStatus] = useState(null);
  const [file, setFile] = useState(null);
  const [copies, setCopies] = useState(1);
  const [pageSize, setPageSize] = useState('A4');
  const [pageRanges, setPageRanges] = useState('');
  const [fitToPage, setFitToPage] = useState(true);
  const [tonerSave, setTonerSave] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [queueBusy, setQueueBusy] = useState(false);
  const [queueMsg, setQueueMsg] = useState(null);

  const fileInputRef = useRef(null);

  const fetchStatus = async (activeToken) => {
    if (!activeToken) return;
    try {
      const res = await fetch('/api/status', {
        headers: { Authorization: `Bearer ${activeToken}` },
      });
      if (res.status === 401) {
        handleLogout();
        return;
      }
      if (res.ok) {
        setStatus(await res.json());
      }
    } catch {
      setStatus({ state: 'unknown', message: 'Cannot reach print server', jobs: [] });
    }
  };

  useEffect(() => {
    if (!token) return;
    fetchStatus(token);
    const id = setInterval(() => fetchStatus(token), 3000);
    return () => clearInterval(id);
  }, [token]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginError('');
    setLoggingIn(true);
    try {
      const res = await fetch('/api/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      const data = await res.json();
      if (!res.ok) {
        setLoginError(data.error || 'Login failed');
        return;
      }
      sessionStorage.setItem('print_token', data.token);
      setToken(data.token);
      setPassword('');
    } catch {
      setLoginError('Unable to reach server');
    } finally {
      setLoggingIn(false);
    }
  };

  const handleLogout = async () => {
    const oldToken = token;
    sessionStorage.removeItem('print_token');
    setToken('');
    setStatus(null);
    setFile(null);
    setFeedback(null);
    if (oldToken) {
      fetch('/api/logout', {
        method: 'POST',
        headers: { Authorization: `Bearer ${oldToken}` },
      }).catch(() => {});
    }
  };

  const handleFilePick = (picked) => {
    setFeedback(null);
    if (picked) setFile(picked);
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) handleFilePick(dropped);
  };

  const queueAction = async (path, body = null) => {
    setQueueBusy(true);
    setQueueMsg(null);
    try {
      const res = await fetch(path, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          ...(body ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (res.status === 401) {
        handleLogout();
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        setQueueMsg({ type: 'error', text: data.error || 'Action failed' });
      } else {
        setQueueMsg({ type: 'success', text: data.message || 'Done' });
      }
      fetchStatus(token);
    } catch {
      setQueueMsg({ type: 'error', text: 'Network error while updating queue.' });
    } finally {
      setQueueBusy(false);
    }
  };

  const handlePrint = async (e) => {
    e.preventDefault();
    if (!file) {
      setFeedback({ type: 'error', text: 'Please select a file to print.' });
      return;
    }
    setSubmitting(true);
    setFeedback(null);
    try {
      const form = new FormData();
      form.append('file', file);
      form.append('copies', String(copies));
      form.append('pageSize', pageSize);
      form.append('pageRanges', pageRanges.trim());
      form.append('fitToPage', String(fitToPage));
      form.append('tonerSave', String(tonerSave));

      const res = await fetch('/api/print', {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      if (res.status === 401) {
        handleLogout();
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        setFeedback({ type: 'error', text: data.error || 'Failed to submit job' });
        return;
      }
      setFeedback({
        type: 'success',
        text: `Submitted "${data.filename}" (${data.copies}× ${data.pageSize}, pages: ${data.pageRanges}). ${data.message}`,
      });
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
      fetchStatus(token);
    } catch {
      setFeedback({ type: 'error', text: 'Network error while sending print job.' });
    } finally {
      setSubmitting(false);
    }
  };

  if (!token) {
    return (
      <main className="auth-page">
        <div className="card auth-card">
          <div className="brand">
            <div className="brand-icon" aria-hidden="true">🖨️</div>
            <div>
              <h1>Home Print Server</h1>
              <p className="muted">Sign in to upload &amp; print documents</p>
            </div>
          </div>
          <form onSubmit={handleLogin} className="stack">
            <label className="field">
              <span>Username</span>
              <input
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                placeholder="admin"
              />
            </label>
            <label className="field">
              <span>Password</span>
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                placeholder="••••••••"
              />
            </label>
            {loginError && <div className="alert alert-error">{loginError}</div>}
            <button type="submit" className="btn btn-primary" disabled={loggingIn}>
              {loggingIn ? 'Signing in…' : 'Sign In'}
            </button>
          </form>
        </div>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-icon" aria-hidden="true">🖨️</span>
          <div>
            <h1>Home Print Server</h1>
            <p className="muted">{status?.printer || 'Ricoh SP 210SU'}</p>
          </div>
        </div>
        <div className="topbar-actions">
          <StatusBadge state={status?.state} />
          <button type="button" className="btn btn-ghost" onClick={handleLogout}>
            Sign out
          </button>
        </div>
      </header>

      <main className="grid">
        <section className="card">
          <h2>Upload &amp; Print</h2>
          <form onSubmit={handlePrint} className="stack">
            <div
              className={`dropzone ${dragOver ? 'drag-over' : ''} ${file ? 'has-file' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') fileInputRef.current?.click();
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept={ALLOWED_EXT}
                onChange={(e) => handleFilePick(e.target.files?.[0])}
                hidden
              />
              {file ? (
                <>
                  <strong>{file.name}</strong>
                  <span className="muted">{(file.size / 1024).toFixed(1)} KB · Click to change</span>
                </>
              ) : (
                <>
                  <strong>Drop a file here or click to browse</strong>
                  <span className="muted">PDF, PNG, JPG, or TXT</span>
                </>
              )}
            </div>

            <div className="options-row">
              <label className="field">
                <span>Copies</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={copies}
                  onChange={(e) => setCopies(Math.max(1, Math.min(20, Number(e.target.value) || 1)))}
                />
              </label>

              <label className="field">
                <span>Paper Size</span>
                <select value={pageSize} onChange={(e) => setPageSize(e.target.value)}>
                  {PAPER_SIZES.map((s) => (
                    <option key={s} value={s}>{s}</option>
                  ))}
                </select>
              </label>
            </div>

            <label className="field">
              <span>Pages <span className="muted">(leave blank for All)</span></span>
              <input
                type="text"
                value={pageRanges}
                onChange={(e) => setPageRanges(e.target.value)}
                placeholder="All — or e.g. 1, 2-4, 1,3,5"
              />
            </label>

            <div className="toggles">
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={fitToPage}
                  onChange={(e) => setFitToPage(e.target.checked)}
                />
                <span>Fit to page</span>
              </label>
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={tonerSave}
                  onChange={(e) => setTonerSave(e.target.checked)}
                />
                <span>Toner save</span>
              </label>
            </div>

            {feedback && (
              <div className={`alert ${feedback.type === 'error' ? 'alert-error' : 'alert-ok'}`}>
                {feedback.text}
              </div>
            )}

            <button type="submit" className="btn btn-primary" disabled={submitting || !file}>
              {submitting ? 'Sending to printer…' : 'Print Now'}
            </button>
          </form>
        </section>

        <section className="card">
          <div className="section-head">
            <h2>Printer Status &amp; Queue</h2>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => fetchStatus(token)}>
              Refresh
            </button>
          </div>
          <p className="status-text">{status?.message || 'Checking printer status…'}</p>

          {status?.paused && (
            <button
              type="button"
              className="btn btn-primary btn-sm resume-btn"
              disabled={queueBusy}
              onClick={() => queueAction('/api/printer/resume')}
            >
              Resume Printer
            </button>
          )}

          <div className="queue-block">
            <div className="section-head">
              <h3>Active Queue ({status?.jobs?.length || 0})</h3>
              {status?.jobs?.length > 0 && (
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  disabled={queueBusy}
                  onClick={() => {
                    if (window.confirm('Cancel all queued print jobs and clear spool data?')) {
                      queueAction('/api/jobs/cancel-all');
                    }
                  }}
                >
                  Cancel All
                </button>
              )}
            </div>

            {queueMsg && (
              <div className={`alert ${queueMsg.type === 'error' ? 'alert-error' : 'alert-ok'}`}>
                {queueMsg.text}
              </div>
            )}

            {status?.jobs?.length ? (
              <ul className="job-list-cards">
                {status.jobs.map((job) => {
                  const id = typeof job === 'string' ? job : job.id;
                  const owner = typeof job === 'string' ? '' : job.owner;
                  const sizeKb = typeof job === 'string' ? '' : `${(Number(job.size) / 1024).toFixed(0)} KB`;
                  return (
                    <li key={id} className="job-item">
                      <div className="job-meta">
                        <strong>{id}</strong>
                        {owner && <span className="muted">{owner} · {sizeKb}</span>}
                      </div>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={queueBusy}
                        onClick={() => queueAction('/api/jobs/cancel', { jobId: id })}
                      >
                        Cancel
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="muted">No active jobs. Completed job data is cleared automatically.</p>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
