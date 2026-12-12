import React, { useState } from 'react';
import axios from 'axios';
import {
  ShieldCheck,
  ShieldAlert,
  Clock,
  Code,
  AlertTriangle,
  RefreshCw,
  Copy,
  ThumbsDown,
  Info,
} from 'lucide-react';
import { mapFriendlyError, saveLocalFeedback } from '../utils/workbenchUtils';

/* global __API_BASE__ */
const API_BASE = typeof __API_BASE__ !== 'undefined' ? __API_BASE__ : '';

export default function VerdictBanner({ result }) {
  const [feedbackSaved, setFeedbackSaved] = useState(false);

  if (!result) return null;
  const {
    allowed,
    reasons,
    sql,
    timings_ms,
    retried,
    explanation,
    explain_warning,
    restated_question,
    tables_used,
    low_confidence,
    confidence_reason,
  } = result;
  const friendlyErr = !allowed ? mapFriendlyError(reasons, result.statusCode) : null;

  const copySQL = () => sql && navigator.clipboard.writeText(sql);

  const handleThumbsDown = async () => {
    saveLocalFeedback({
      requestId: result.request_id || 'local',
      question: result.question || '',
      sql: sql || '',
      rating: -1,
    });
    setFeedbackSaved(true);
    try {
      if (result.request_id) {
        await axios.post(`${API_BASE}/v1/feedback`, {
          request_id: result.request_id,
          rating: -1,
          comment: 'User flagged incorrect answer in Workbench UI',
        });
      }
    } catch {
      // Saved locally even if server feedback endpoint is unreachable
    }
  };

  return (
    <div className="space-y-4 fade-in">
      {/* ── Verdict Header ─────────────────────────── */}
      <div className={`rounded-2xl p-5 ${allowed ? 'verdict-allowed' : 'verdict-blocked'}`}>
        <div className="flex items-start gap-3">
          <div className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${
            allowed ? 'bg-emerald-100' : 'bg-rose-100'
          }`}>
            {allowed
              ? <ShieldCheck className="w-5 h-5 text-emerald-600" />
              : <ShieldAlert className="w-5 h-5 text-rose-600" />}
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className={`font-bold text-sm ${allowed ? 'text-emerald-800' : 'text-rose-800'}`}>
                {allowed ? '✓ Query Allowed' : '✗ Blocked by Guardrail'}
              </h3>
              {result.consensus_score && (
                <span className="pill pill-emerald">🏆 Consensus: {result.consensus_score} agreed</span>
              )}
              {retried && (
                <span className="pill pill-amber">
                  <RefreshCw className="w-3 h-3" /> Self-Corrected
                </span>
              )}
            </div>
            <p className={`text-xs mt-1 ${allowed ? 'text-emerald-700' : 'text-rose-700'}`}>
              {allowed
                ? 'Passed AST validation, table/column allowlist, and read-only connection authorizer.'
                : 'Safety layer intercepted query before execution.'}
            </p>
          </div>
        </div>

        {/* Block / Plain-English Error */}
        {!allowed && friendlyErr && (
          <div className="mt-4 pt-3 border-t border-rose-200 space-y-2">
            <p className="text-xs font-bold text-rose-800">{friendlyErr.title}</p>
            <p className="text-xs text-rose-700">{friendlyErr.detail}</p>
            {reasons?.length > 0 && (
              <ul className="space-y-1">
                {reasons.map((r, i) => (
                  <li key={i} className="text-[11px] font-mono text-rose-700 bg-rose-100 border border-rose-200 rounded-lg px-3 py-1">
                    • {r}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {/* ── Low-Confidence Cue ────────────────────── */}
      {allowed && low_confidence && (
        <div className="rounded-xl bg-amber-50 border border-amber-300 px-4 py-2.5 text-xs text-amber-900 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <div>
            <strong>Low confidence:</strong> {confidence_reason || 'Review the generated SQL carefully before trusting this answer.'}
          </div>
        </div>
      )}

      {/* ── EXPLAIN Cost Guard Warning ─────────────── */}
      {explain_warning && (
        <div className="rounded-xl bg-amber-50 border border-amber-200 px-4 py-2.5 text-xs text-amber-800 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <span>{explain_warning}</span>
        </div>
      )}

      {/* ── Plain-English Explanation & Trust Notice ─ */}
      {allowed && (
        <div className="card p-4 space-y-2 bg-slate-50/70">
          {restated_question && (
            <p className="text-xs text-slate-700">
              <strong className="text-slate-900">Restated:</strong> {restated_question}
            </p>
          )}
          {!restated_question && explanation && (
            <p className="text-xs text-slate-700">
              <strong className="text-slate-900">What this query did:</strong> {explanation}
            </p>
          )}
          {tables_used?.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-slate-500 font-medium">Tables used:</span>
              {tables_used.map((t) => (
                <span key={t} className="px-2 py-0.5 rounded-md bg-indigo-50 text-indigo-700 font-mono">
                  {t}
                </span>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-slate-500">
            <span className="flex items-center gap-1">
              <Info className="w-3.5 h-3.5 text-slate-400" />
              AI-generated answers can be wrong — verify the SQL and results before making decisions.
            </span>
            <button
              type="button"
              onClick={handleThumbsDown}
              disabled={feedbackSaved}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-rose-50 hover:text-rose-700 text-slate-600 disabled:opacity-60"
            >
              <ThumbsDown className="w-3 h-3" />
              {feedbackSaved ? 'Feedback saved locally' : 'Wrong answer?'}
            </button>
          </div>
        </div>
      )}

      {/* ── Generated SQL ─────────────────────────── */}
      <div className="card p-5">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <Code className="w-4 h-4 text-indigo-500" />
            <span className="text-sm font-semibold text-slate-700">Generated SQL</span>
          </div>
          <div className="flex items-center gap-3">
            {timings_ms && (
              <div className="flex items-center gap-2 text-xs text-slate-400 font-mono">
                <Clock className="w-3.5 h-3.5 text-indigo-400" />
                <span>Total: {timings_ms.total_ms || 0}ms</span>
                <span className="text-slate-300">|</span>
                <span>Inf: {timings_ms.inference_ms || 0}ms</span>
                <span className="text-slate-300">|</span>
                <span>Exec: {timings_ms.execution_ms || 0}ms</span>
              </div>
            )}
            {sql && (
              <button
                onClick={copySQL}
                className="btn-secondary flex items-center gap-1.5 !py-1 !px-2.5 !text-xs"
              >
                <Copy className="w-3 h-3" /> Copy
              </button>
            )}
          </div>
        </div>
        <div className="code-block">
          <code>{sql || '-- No SQL generated'}</code>
        </div>

        {/* Attempt list */}
        {result.attempts?.length > 0 && (
          <div className="mt-4 pt-3 border-t border-slate-100">
            <p className="text-xs font-semibold text-slate-500 mb-2">
              Generation Attempts ({result.attempts.length}):
            </p>
            <div className="space-y-1.5">
              {result.attempts.map((att, idx) => (
                <div key={idx} className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs font-mono">
                  <span className="text-slate-500">#{att.attempt_index ?? idx + 1}</span>
                  <code className="text-slate-700 truncate max-w-xs mx-2">{att.sql}</code>
                  <span className={`pill ${att.status === 'ok' ? 'pill-emerald' : 'pill-rose'}`}>
                    {att.status}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
