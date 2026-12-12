import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { Database, ShieldAlert, CheckCircle2, Trash2, X, Copy, Terminal } from 'lucide-react';

/* global __API_BASE__ */
const API_BASE = typeof __API_BASE__ !== 'undefined' ? __API_BASE__ : '';

export default function ConnectionManagerModal({
  isOpen,
  onClose,
  onConnected,
  adminKey,
  onAdminKeyChange,
}) {
  const [form, setForm] = useState({
    name: '',
    db_type: 'postgres',
    host: '127.0.0.1',
    port: '5432',
    database: '',
    username: '',
    password: '',
    ssl_mode: '',
  });
  const [saved, setSaved] = useState([]);
  const [testResult, setTestResult] = useState(null);
  const [readonlySql, setReadonlySql] = useState('');
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};

  const loadConnections = async () => {
    try {
      const res = await axios.get(`${API_BASE}/v1/connections`, { headers });
      setSaved(res.data?.connections || []);
    } catch {
      // Ignore if admin key not yet entered
    }
  };

  useEffect(() => {
    if (isOpen) loadConnections();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, adminKey]);

  if (!isOpen) return null;

  const handleTypeChange = (nextType) => {
    setForm((prev) => ({
      ...prev,
      db_type: nextType,
      port: nextType === 'postgres' ? '5432' : nextType === 'mysql' ? '3306' : '',
    }));
    setTestResult(null);
    setReadonlySql('');
  };

  const payloadFromForm = () => ({
    name: form.name.trim() || form.database.trim() || `${form.db_type}_db`,
    db_type: form.db_type,
    host: form.db_type === 'sqlite' ? '' : form.host.trim(),
    port: form.db_type === 'sqlite' || !form.port ? null : Number(form.port),
    database: form.database.trim(),
    username: form.db_type === 'sqlite' ? '' : form.username.trim(),
    password: form.db_type === 'sqlite' ? '' : form.password,
    ssl_mode: form.db_type === 'sqlite' ? '' : form.ssl_mode,
  });

  const handleTest = async () => {
    setBusy(true);
    setErrorMsg('');
    setTestResult(null);
    try {
      const res = await axios.post(`${API_BASE}/v1/connections/test`, payloadFromForm(), { headers });
      setTestResult(res.data);
    } catch (err) {
      setErrorMsg(err.response?.data?.detail || err.message || 'Connection test failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateReadonlySql = async () => {
    try {
      const res = await axios.post(
        `${API_BASE}/v1/connections/readonly-sql`,
        { db_type: form.db_type, database: form.database.trim() || 'app_db' },
        { headers }
      );
      setReadonlySql(res.data?.sql || '');
    } catch (err) {
      setErrorMsg(err.response?.data?.detail || 'Could not generate read-only user SQL.');
    }
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setBusy(true);
    setErrorMsg('');
    try {
      const res = await axios.post(`${API_BASE}/v1/connections`, payloadFromForm(), { headers });
      await loadConnections();
      onConnected?.(res.data?.connection?.id);
      onClose();
    } catch (err) {
      setErrorMsg(err.response?.data?.detail || err.message || 'Could not save connection.');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (connId) => {
    try {
      await axios.delete(`${API_BASE}/v1/connections/${encodeURIComponent(connId)}`, { headers });
      await loadConnections();
      onConnected?.(null);
    } catch (err) {
      setErrorMsg(err.response?.data?.detail || 'Failed to delete connection.');
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="conn-modal-title"
    >
      <div className="bg-white rounded-2xl shadow-xl border border-slate-200 max-w-2xl w-full max-h-[90vh] overflow-y-auto p-6 space-y-5">
        <div className="flex items-center justify-between border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <Database className="w-5 h-5 text-indigo-600" />
            <h2 id="conn-modal-title" className="text-base font-bold text-slate-900">
              Connect a Database
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close connection dialog"
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block text-xs font-medium text-slate-700">
              Connection Name
              <input
                type="text"
                placeholder="e.g. Sales Postgres"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
              />
            </label>
            <label className="block text-xs font-medium text-slate-700">
              Database Type
              <select
                value={form.db_type}
                onChange={(e) => handleTypeChange(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm bg-white"
              >
                <option value="postgres">PostgreSQL</option>
                <option value="mysql">MySQL / MariaDB</option>
                <option value="sqlite">SQLite (local file path)</option>
              </select>
            </label>
          </div>

          {form.db_type !== 'sqlite' && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="sm:col-span-2 block text-xs font-medium text-slate-700">
                Host
                <input
                  type="text"
                  required
                  value={form.host}
                  onChange={(e) => setForm({ ...form, host: e.target.value })}
                  placeholder="127.0.0.1 or host.docker.internal"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                />
              </label>
              <label className="block text-xs font-medium text-slate-700">
                Port
                <input
                  type="number"
                  value={form.port}
                  onChange={(e) => setForm({ ...form, port: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                />
              </label>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="block text-xs font-medium text-slate-700">
              {form.db_type === 'sqlite' ? 'SQLite File Path' : 'Database Name'}
              <input
                type="text"
                required
                value={form.database}
                onChange={(e) => setForm({ ...form, database: e.target.value })}
                placeholder={form.db_type === 'sqlite' ? 'db/seeds/chinook.sqlite' : 'chinook'}
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
              />
            </label>
            {form.db_type !== 'sqlite' && (
              <>
                <label className="block text-xs font-medium text-slate-700">
                  Username
                  <input
                    type="text"
                    value={form.username}
                    onChange={(e) => setForm({ ...form, username: e.target.value })}
                    placeholder="t2s_readonly"
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                  />
                </label>
                <label className="block text-xs font-medium text-slate-700">
                  Password
                  <input
                    type="password"
                    value={form.password}
                    onChange={(e) => setForm({ ...form, password: e.target.value })}
                    placeholder="••••••••"
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm"
                  />
                </label>
              </>
            )}
          </div>

          {form.db_type !== 'sqlite' && (
            <label className="block text-xs font-medium text-slate-700">
              TLS / SSL Mode
              <select
                value={form.ssl_mode}
                onChange={(e) => setForm({ ...form, ssl_mode: e.target.value })}
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs bg-white"
              >
                <option value="">Default (prefer TLS if supported)</option>
                <option value="require">Require TLS (sslmode=require)</option>
                <option value="verify-full">Verify Certificate & Hostname (sslmode=verify-full)</option>
              </select>
            </label>
          )}

          <label className="block text-xs font-medium text-slate-700">
            Admin Key (required only when ENV=production; stored in sessionStorage for 30 min)
            <input
              type="password"
              value={adminKey}
              onChange={(e) => onAdminKeyChange?.(e.target.value)}
              placeholder="Optional X-Admin-Key for production servers"
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs"
            />
          </label>

          {errorMsg && (
            <div className="rounded-xl bg-rose-50 border border-rose-200 p-3 text-xs text-rose-700">
              {errorMsg}
            </div>
          )}

          {testResult && (
            <div className="space-y-2">
              <div
                className={`rounded-xl border p-3 text-xs flex items-start gap-2 ${
                  testResult.ok
                    ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                    : 'bg-rose-50 border-rose-200 text-rose-700'
                }`}
              >
                {testResult.ok ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
                ) : (
                  <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
                )}
                <div>
                  {testResult.ok
                    ? `Connected to ${testResult.dialect} (${testResult.table_count} tables found).`
                    : `Connection failed: ${testResult.error || 'Unknown error'}`}
                  {testResult.docker_hint && (
                    <p className="mt-1 text-amber-700 font-medium">{testResult.docker_hint}</p>
                  )}
                </div>
              </div>

              {testResult.ok && testResult.can_write && (
                <div className="rounded-xl bg-amber-50 border border-amber-300 p-3 text-xs text-amber-900 space-y-2">
                  <div className="flex items-start gap-2">
                    <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                    <div>
                      <strong>Read-Only Account Recommended:</strong> {testResult.privilege_warning}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={handleGenerateReadonlySql}
                    className="btn-secondary !text-xs flex items-center gap-1.5"
                  >
                    <Terminal className="w-3.5 h-3.5" />
                    Generate Safe Read-Only User SQL
                  </button>
                </div>
              )}
            </div>
          )}

          {readonlySql && (
            <div className="rounded-xl bg-slate-900 text-slate-100 p-3 text-xs space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-indigo-300">
                  Run as DBA / Admin to create a read-only user:
                </span>
                <button
                  type="button"
                  onClick={() => navigator.clipboard.writeText(readonlySql)}
                  className="text-xs px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 flex items-center gap-1"
                >
                  <Copy className="w-3 h-3" /> Copy SQL
                </button>
              </div>
              <pre className="overflow-x-auto text-[11px] leading-relaxed">{readonlySql}</pre>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={handleTest}
              disabled={busy || !form.database.trim()}
              className="btn-secondary !text-xs"
            >
              {busy ? 'Testing…' : 'Test Connection'}
            </button>
            <button
              type="submit"
              disabled={busy || !form.database.trim()}
              className="btn-primary !text-xs"
            >
              Save & Connect
            </button>
          </div>
        </form>

        {saved.length > 0 && (
          <div className="border-t border-slate-100 pt-4 space-y-2">
            <h3 className="text-xs font-semibold text-slate-600 uppercase tracking-wide">
              Saved Connections
            </h3>
            <ul className="space-y-1.5">
              {saved.map((c) => (
                <li
                  key={c.id}
                  className="flex items-center justify-between rounded-xl border border-slate-200 px-3 py-2 text-xs"
                >
                  <div>
                    <span className="font-semibold text-slate-800">{c.name}</span>
                    <span className="ml-2 text-slate-500">
                      ({c.db_type} · {c.database})
                    </span>
                    {c.can_write && (
                      <span className="ml-2 px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 text-[10px]">
                        write-capable user
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleDelete(c.id)}
                    aria-label={`Delete connection ${c.name}`}
                    className="p-1 text-slate-400 hover:text-rose-600"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
