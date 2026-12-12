import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { Database, Table, Columns3, KeyRound, ChevronRight, ChevronDown, Search, Plus } from 'lucide-react';

/* global __API_BASE__ */
const API_BASE = typeof __API_BASE__ !== 'undefined' ? __API_BASE__ : '';

export default function SchemaTreeSidebar({
  databases = [],
  selectedDb,
  onSelectDb,
  onSuggestQuestion,
  onOpenConnect,
  refreshToken = 0,
}) {
  const [tree, setTree] = useState([]);
  const [expandedTables, setExpandedTables] = useState({});
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!selectedDb) {
      setTree([]);
      return;
    }
    let active = true;
    setLoading(true);
    axios
      .get(`${API_BASE}/v1/databases/${encodeURIComponent(selectedDb)}/tree`)
      .then((res) => {
        if (!active) return;
        const tbls = res.data?.tables || [];
        setTree(tbls);
        if (tbls.length > 0) {
          setExpandedTables({ [tbls[0].name]: true });
        }
      })
      .catch(() => {
        if (active) setTree([]);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedDb, refreshToken]);

  const toggleTable = (name) => {
    setExpandedTables((prev) => ({ ...prev, [name]: !prev[name] }));
  };

  const q = search.trim().toLowerCase();
  const filteredTables = q
    ? tree.filter(
        (t) =>
          t.name.toLowerCase().includes(q) ||
          t.columns.some((c) => c.name.toLowerCase().includes(q))
      )
    : tree;

  return (
    <aside
      aria-label="Database schema explorer"
      className="card p-4 flex flex-col gap-3 lg:sticky lg:top-20 lg:max-h-[calc(100vh-7rem)] overflow-hidden"
    >
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          <Database className="w-4 h-4 text-indigo-600" />
          <h2 className="text-xs font-bold uppercase tracking-wide text-slate-700">
            Schema Explorer
          </h2>
        </div>
        <button
          type="button"
          onClick={onOpenConnect}
          className="text-[11px] font-medium px-2 py-1 rounded-lg bg-indigo-50 text-indigo-700 hover:bg-indigo-100 flex items-center gap-1"
        >
          <Plus className="w-3 h-3" /> Connect
        </button>
      </div>

      {/* Database Switcher */}
      <label className="block text-[11px] text-slate-500">
        Active Database
        <select
          value={selectedDb}
          onChange={(e) => onSelectDb(e.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs bg-white text-slate-800"
        >
          {databases.length === 0 && <option value="">No databases found</option>}
          {databases.map((db) => (
            <option key={db.db_id} value={db.db_id}>
              {db.db_id} ({db.dialect || 'sqlite'})
            </option>
          ))}
        </select>
      </label>

      {/* Filter */}
      <div className="relative">
        <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Filter tables or columns…"
          aria-label="Filter tables or columns"
          className="w-full pl-8 pr-2.5 py-1.5 text-xs rounded-lg border border-slate-200 bg-white focus:border-indigo-400 outline-none"
        />
      </div>

      {/* Tables & Columns Tree */}
      <div className="overflow-y-auto flex-1 space-y-1 pr-1">
        {loading && <p className="text-xs text-slate-400 py-2">Loading schema…</p>}
        {!loading && filteredTables.length === 0 && (
          <p className="text-xs text-slate-400 py-2">No tables match your filter.</p>
        )}
        {filteredTables.map((tbl) => {
          const isOpen = Boolean(expandedTables[tbl.name]);
          return (
            <div key={tbl.name} className="rounded-lg border border-slate-100 bg-slate-50/60">
              <div className="flex items-center justify-between px-2 py-1.5">
                <button
                  type="button"
                  onClick={() => toggleTable(tbl.name)}
                  aria-expanded={isOpen}
                  className="flex items-center gap-1.5 text-left text-xs font-semibold text-slate-800 hover:text-indigo-600 flex-1 min-w-0"
                >
                  {isOpen ? (
                    <ChevronDown className="w-3.5 h-3.5 shrink-0 text-slate-400" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 shrink-0 text-slate-400" />
                  )}
                  <Table className="w-3.5 h-3.5 shrink-0 text-indigo-500" />
                  <span className="truncate">{tbl.name}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onSuggestQuestion?.(`Show the first 10 rows from ${tbl.name}`)}
                  title={`Ask about ${tbl.name}`}
                  className="text-[10px] px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-500 hover:text-indigo-600 shrink-0"
                >
                  {tbl.row_count >= 0 ? `${tbl.row_count}` : 'Ask'}
                </button>
              </div>
              {isOpen && (
                <ul className="px-3 pb-2 space-y-0.5 border-t border-slate-100 pt-1">
                  {tbl.columns.map((col) => (
                    <li
                      key={col.name}
                      className="flex items-center justify-between text-[11px] text-slate-600 py-0.5"
                    >
                      <span className="flex items-center gap-1 truncate">
                        {col.primary_key ? (
                          <KeyRound className="w-3 h-3 text-amber-500 shrink-0" />
                        ) : (
                          <Columns3 className="w-3 h-3 text-slate-400 shrink-0" />
                        )}
                        <span className="truncate">{col.name}</span>
                      </span>
                      <span className="text-[10px] font-mono text-slate-400 ml-2 shrink-0">
                        {col.type}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
