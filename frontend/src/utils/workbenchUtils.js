/**
 * Pure utility helpers for the Text-to-SQL Workbench UI.
 */

export function mapFriendlyError(reasons = [], statusCode = null) {
  const joined = (Array.isArray(reasons) ? reasons : [String(reasons || '')])
    .join(' ')
    .toLowerCase();

  if (statusCode === 504 || joined.includes('timed out') || joined.includes('timeout')) {
    return {
      title: 'Query timed out',
      detail: 'The database or model took too long to respond. Try narrowing your question with a specific filter or date range.',
    };
  }
  if (
    statusCode === 503 ||
    joined.includes('upstream') ||
    joined.includes('model') ||
    joined.includes('backendloaderror')
  ) {
    return {
      title: 'Model unavailable',
      detail: 'The AI model is currently unavailable or still starting up. Check the model server or try again in a moment.',
    };
  }
  if (
    joined.includes('network error') ||
    joined.includes('econnrefused') ||
    joined.includes('connection') ||
    statusCode === 502
  ) {
    return {
      title: 'Connection lost',
      detail: 'Could not reach the API or database server. Verify the server is running and your connection settings are valid.',
    };
  }
  if (
    joined.includes('blocked') ||
    joined.includes('drop') ||
    joined.includes('insert') ||
    joined.includes('update') ||
    joined.includes('delete') ||
    joined.includes('read-only') ||
    joined.includes('ast')
  ) {
    return {
      title: 'Query blocked for safety',
      detail: 'Only read-only SELECT questions are allowed in the web workbench. Requests that modify or delete data are automatically stopped.',
    };
  }
  return {
    title: 'Could not run query',
    detail: (Array.isArray(reasons) && reasons[0]) || 'An unexpected error occurred while processing your question.',
  };
}

export function sortRows(rows = [], colIdx = null, dir = 'asc') {
  if (colIdx === null || colIdx < 0) return rows;
  const mult = dir === 'desc' ? -1 : 1;
  return [...rows].sort((a, b) => {
    const va = a[colIdx];
    const vb = b[colIdx];
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    const na = Number(va);
    const nb = Number(vb);
    if (!Number.isNaN(na) && !Number.isNaN(nb) && va !== '' && vb !== '') {
      return (na - nb) * mult;
    }
    return String(va).localeCompare(String(vb)) * mult;
  });
}

export function paginateRows(rows = [], page = 1, pageSize = 25) {
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = (safePage - 1) * pageSize;
  return {
    page: safePage,
    totalPages,
    items: rows.slice(start, start + pageSize),
  };
}

export function buildCsvString(columns = [], rows = []) {
  const esc = (v) => {
    const s = v === null || v === undefined ? '' : String(v);
    if (/[",\n\r]/.test(s)) {
      return `"${s.replace(/"/g, '""')}"`;
    }
    return s;
  };
  return [columns.map(esc).join(','), ...rows.map((r) => r.map(esc).join(','))].join('\n');
}

const FEEDBACK_STORAGE_KEY = 't2s_feedback_v1';

export function saveLocalFeedback(entry, storage = null) {
  const target = storage || (typeof window !== 'undefined' ? window.localStorage : null);
  if (!target) return [];
  const existing = loadLocalFeedback(target);
  const next = [{ ...entry, savedAt: new Date().toISOString() }, ...existing].slice(0, 50);
  target.setItem(FEEDBACK_STORAGE_KEY, JSON.stringify(next));
  return next;
}

export function loadLocalFeedback(storage = null) {
  const target = storage || (typeof window !== 'undefined' ? window.localStorage : null);
  if (!target) return [];
  try {
    const raw = target.getItem(FEEDBACK_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export const SESSION_TTL_MS = 30 * 60 * 1000;

export function setSessionSecret(key, value, storage = null, now = Date.now(), ttlMs = SESSION_TTL_MS) {
  const target = storage || (typeof window !== 'undefined' ? window.sessionStorage : null);
  if (!target) return;
  if (!value) {
    target.removeItem(key);
    target.removeItem(`${key}_exp`);
    return;
  }
  target.setItem(key, value);
  target.setItem(`${key}_exp`, String(now + ttlMs));
}

export function getSessionSecret(key, storage = null, now = Date.now()) {
  const target = storage || (typeof window !== 'undefined' ? window.sessionStorage : null);
  if (!target) return '';
  const val = target.getItem(key) || '';
  const exp = Number(target.getItem(`${key}_exp`) || '0');
  if (!val || (exp > 0 && now > exp)) {
    target.removeItem(key);
    target.removeItem(`${key}_exp`);
    return '';
  }
  return val;
}

export function clearSessionSecrets(keys = ['t2s_api_key', 't2s_admin_key'], storage = null) {
  const target = storage || (typeof window !== 'undefined' ? window.sessionStorage : null);
  if (!target) return;
  for (const k of keys) {
    target.removeItem(k);
    target.removeItem(`${k}_exp`);
  }
}
