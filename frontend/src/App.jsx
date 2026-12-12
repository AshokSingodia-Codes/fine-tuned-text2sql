import React, { useEffect, useState } from 'react';
import Header from './components/Header';
import DatabaseSelector from './components/DatabaseSelector';
import QueryWorkspace from './components/QueryWorkspace';
import VerdictBanner from './components/VerdictBanner';
import ResultTable from './components/ResultTable';
import RedTeamLab from './components/RedTeamLab';
import MetricsDashboard from './components/MetricsDashboard';
import SchemaTreeSidebar from './components/SchemaTreeSidebar';
import ConnectionManagerModal from './components/ConnectionManagerModal';
import { clearSessionSecrets, getSessionSecret, setSessionSecret } from './utils/workbenchUtils';
import { MessageSquare, ShieldAlert, BarChart3, History, AlertTriangle, Code } from 'lucide-react';
import axios from 'axios';

// __API_BASE__ is injected at Vite build time via vite.config.js define.
// Empty string in local dev (uses proxy). Set VITE_API_BASE_URL on Netlify.
/* global __API_BASE__ */
const API_BASE = typeof __API_BASE__ !== 'undefined' ? __API_BASE__ : '';

export default function App() {
  const [selectedDb, setSelectedDb] = useState('');
  const [includeSamples, setIncludeSamples] = useState(false);
  const [enableConsensus, setEnableConsensus] = useState(false);
  const [apiKey, setApiKey] = useState(() => getSessionSecret('t2s_api_key'));
  const [adminKey, setAdminKey] = useState(() => getSessionSecret('t2s_admin_key'));
  const [activeTab, setActiveTab] = useState('workspace');
  const [loading, setLoading] = useState(false);
  const [queryResult, setQueryResult] = useState(null);
  const [databases, setDatabases] = useState([]);
  const [serverConfig, setServerConfig] = useState({ model_mode: 'local' });
  const [connectOpen, setConnectOpen] = useState(false);
  const [refreshToken, setRefreshToken] = useState(0);
  const [history, setHistory] = useState([]);
  const [abortCtrl, setAbortCtrl] = useState(null);
  const [activeClientReqId, setActiveClientReqId] = useState('');

  const refreshDatabases = async () => {
    try {
      const [dbRes, cfgRes] = await Promise.all([
        axios.get(`${API_BASE}/v1/databases`),
        axios.get(`${API_BASE}/v1/config`).catch(() => ({ data: { model_mode: 'local' } })),
      ]);
      const list = dbRes.data?.databases || [];
      setDatabases(list);
      setServerConfig(cfgRes.data || { model_mode: 'local' });
      if (!selectedDb && list.length > 0) {
        setSelectedDb(list[0].db_id);
      }
    } catch {
      // Handled gracefully in UI
    }
  };

  useEffect(() => {
    refreshDatabases();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshToken]);

  const handleAdminKeyChange = (val) => {
    setAdminKey(val);
    setSessionSecret('t2s_admin_key', val);
  };

  const handleApiKeyChange = (val) => {
    setApiKey(val);
    setSessionSecret('t2s_api_key', val);
  };

  const handleLockSession = () => {
    setApiKey('');
    setAdminKey('');
    clearSessionSecrets();
  };

  const handleCancelQuery = async () => {
    if (abortCtrl) abortCtrl.abort();
    if (activeClientReqId) {
      try {
        const headers = apiKey ? { 'X-API-Key': apiKey } : {};
        await axios.post(`${API_BASE}/v1/query/${encodeURIComponent(activeClientReqId)}/cancel`, {}, { headers });
      } catch {
        // Best effort cancel
      }
    }
    setLoading(false);
  };

  const handleExecuteQuery = async (question) => {
    const reqId = `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const ctrl = new AbortController();
    setAbortCtrl(ctrl);
    setActiveClientReqId(reqId);
    setLoading(true);
    setQueryResult(null);
    try {
      const headers = apiKey ? { 'X-API-Key': apiKey } : {};
      const res = await axios.post(
        `${API_BASE}/v1/query`,
        {
          db_id: selectedDb,
          question,
          include_sample_rows: includeSamples,
          enable_consensus: enableConsensus,
          n_samples: 5,
          client_request_id: reqId,
        },
        { headers, signal: ctrl.signal }
      );
      setQueryResult(res.data);
      setHistory((prev) => [
        {
          question,
          db_id: selectedDb,
          sql: res.data?.sql || '',
          allowed: Boolean(res.data?.allowed),
          row_count: res.data?.row_count ?? 0,
        },
        ...prev,
      ].slice(0, 15));
    } catch (err) {
      setQueryResult({
        allowed: false,
        statusCode: err.response?.status || null,
        reasons: [`API error: ${err.response?.data?.detail || err.message}`],
        sql: '',
        columns: [],
        rows: [],
        row_count: 0,
      });
    } finally {
      setLoading(false);
    }
  };

  const tabs = [
    { id: 'workspace', label: 'Text-to-SQL Workspace', icon: MessageSquare, theme: 'active-indigo' },
    { id: 'redteam',   label: 'Security Red-Team Lab', icon: ShieldAlert,   theme: 'active-rose' },
    { id: 'metrics',   label: 'Model Metrics',         icon: BarChart3,     theme: 'active-teal' },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-slate-50">
      <Header apiKey={apiKey} onApiKeyChange={handleApiKeyChange} onLockSession={handleLockSession} />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-5">

        {/* ── Info banner ───────────────────────────────── */}
        <div className="bg-blue-50 border border-blue-200 rounded-xl px-4 py-3 text-xs text-blue-700 flex items-start gap-2">
          <span className="text-base mt-0.5">ℹ️</span>
          <span>
            <strong>Demo:</strong> Queries run against read-only SQLite databases.
            Upload your own <code className="bg-blue-100 px-1 rounded">.sqlite</code> file below to query your own data.
            DROP / INSERT / UPDATE are always blocked by the AST guardrail.
          </span>
        </div>

        {/* ── Nav tabs ─────────────────────────────── */}
        <div className="flex items-center gap-1.5 border-b border-slate-200 pb-3">
          {tabs.map(({ id, label, icon: Icon, theme }) => (
            <button
              key={id}
              onClick={() => setActiveTab(id)}
              className={`nav-tab ${activeTab === id ? theme : ''}`}
            >
              <Icon className="w-4 h-4" />
              <span className="hidden sm:inline">{label}</span>
              <span className="sm:hidden">{label.split(' ')[0]}</span>
            </button>
          ))}
        </div>

        {/* ── External model warning ────────────────── */}
        {serverConfig.model_mode === 'external' && (
          <div className="bg-amber-50 border border-amber-300 rounded-xl px-4 py-3 text-xs text-amber-900 flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
            <span>
              <strong>External Model Active:</strong> Table names and schema DDL (never result rows) are sent to{' '}
              <code>OPENAI_API_BASE</code> because <code>ALLOW_EXTERNAL_MODEL=true</code> is enabled.
            </span>
          </div>
        )}

        {/* ── Tab content ─────────────────────────────── */}
        {activeTab === 'workspace' && (
          <div className="grid grid-cols-1 lg:grid-cols-[290px_1fr] gap-5 items-start">
            <SchemaTreeSidebar
              databases={databases}
              selectedDb={selectedDb}
              onSelectDb={setSelectedDb}
              onSuggestQuestion={(q) => handleExecuteQuery(q)}
              onOpenConnect={() => setConnectOpen(true)}
              refreshToken={refreshToken}
            />

            <div className="space-y-5 min-w-0">
              <DatabaseSelector
                selectedDb={selectedDb}
                setSelectedDb={setSelectedDb}
                includeSamples={includeSamples}
                setIncludeSamples={setIncludeSamples}
                enableConsensus={enableConsensus}
                setEnableConsensus={setEnableConsensus}
              />
              <QueryWorkspace
                selectedDb={selectedDb}
                onExecute={handleExecuteQuery}
                onCancel={handleCancelQuery}
                loading={loading}
              />
              {queryResult && (
                <div className="space-y-5">
                  <VerdictBanner result={queryResult} />
                  {queryResult.allowed && (
                    <ResultTable
                      columns={queryResult.columns}
                      rows={queryResult.rows}
                      rowCount={queryResult.row_count}
                      truncated={queryResult.truncated}
                      rowCapHit={queryResult.row_cap_hit}
                    />
                  )}
                </div>
              )}

              {history.length > 0 && (
                <div className="card p-4 space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                    <History className="w-3.5 h-3.5 text-indigo-500" />
                    Recent Queries ({history.length})
                  </div>
                  <ul className="space-y-1">
                    {history.map((h, i) => (
                      <li key={i}>
                        <button
                          type="button"
                          onClick={() => handleExecuteQuery(h.question)}
                          className="w-full text-left text-xs px-2.5 py-1.5 rounded-lg hover:bg-slate-50 flex items-center justify-between gap-2 border border-transparent hover:border-slate-200"
                        >
                          <span className="truncate text-slate-700">{h.question}</span>
                          <span className="text-[10px] text-slate-400 shrink-0">
                            {h.db_id} · {h.allowed ? `${h.row_count} rows` : 'blocked'}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>
        )}

        <ConnectionManagerModal
          isOpen={connectOpen}
          onClose={() => setConnectOpen(false)}
          onConnected={(newId) => {
            if (newId) setSelectedDb(newId);
            setRefreshToken((t) => t + 1);
          }}
          adminKey={adminKey}
          onAdminKeyChange={handleAdminKeyChange}
        />

        {activeTab === 'redteam'  && <RedTeamLab />}
        {activeTab === 'metrics'  && <MetricsDashboard />}
      </main>

      {/* ── Footer ─────────────────────────────────── */}
      <footer className="bg-white border-t border-slate-200 py-4 px-6">
        <div className="max-w-7xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-slate-400">
          <span>
            Text-to-SQL Assistant · QLoRA fine-tuned Qwen2.5-Coder-3B ·
            <strong className="text-slate-500"> Non-commercial research demo</strong>
          </span>
          <div className="flex items-center gap-3">
            <span>Built with Qwen · FastAPI · React · sqlglot</span>
            <a
              href="https://github.com/AshokSingodia-Codes/fine-tuned-text2sql"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-1 text-indigo-600 hover:text-indigo-800 font-medium"
            >
              <Code className="w-3.5 h-3.5" /> Source Code
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
