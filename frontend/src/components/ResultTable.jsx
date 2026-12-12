import React, { useState, useMemo } from 'react';
import {
  Table as TableIcon,
  Download,
  Search,
  AlertCircle,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';
import { buildCsvString, paginateRows, sortRows } from '../utils/workbenchUtils';

export default function ResultTable({ columns, rows, rowCount, truncated, rowCapHit }) {
  const [filter, setFilter] = useState('');
  const [sortCol, setSortCol] = useState(null);
  const [sortDir, setSortDir] = useState('asc');
  const [page, setPage] = useState(1);
  const pageSize = 25;

  const filteredRows = useMemo(() => {
    if (!rows) return [];
    if (!filter) return rows;
    const q = filter.toLowerCase();
    return rows.filter((row) => row.some((v) => String(v).toLowerCase().includes(q)));
  }, [rows, filter]);

  const sortedRows = useMemo(() => sortRows(filteredRows, sortCol, sortDir), [filteredRows, sortCol, sortDir]);
  const { page: safePage, totalPages, items: pageRows } = useMemo(
    () => paginateRows(sortedRows, page, pageSize),
    [sortedRows, page]
  );

  if (!columns || columns.length === 0) {
    return (
      <div className="card p-10 text-center fade-in">
        <AlertCircle className="w-8 h-8 text-slate-300 mx-auto mb-2" />
        <p className="text-sm text-slate-500">Query returned no rows.</p>
      </div>
    );
  }

  const toggleSort = (idx) => {
    if (sortCol === idx) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortCol(idx);
      setSortDir('asc');
    }
    setPage(1);
  };

  const exportCSV = () => {
    const csv = buildCsvString(columns, sortedRows);
    const a = document.createElement('a');
    a.href = 'data:text/csv;charset=utf-8,' + encodeURIComponent(csv);
    a.download = 'text2sql_results.csv';
    a.click();
  };

  const isTruncated = Boolean(truncated || rowCapHit);

  return (
    <div className="card p-5 fade-in">
      {/* Controls */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
        <div className="flex flex-wrap items-center gap-2">
          <TableIcon className="w-4 h-4 text-indigo-500" />
          <h3 className="text-sm font-semibold text-slate-800">Query Results</h3>
          <span className="pill pill-slate">
            {rowCount ?? filteredRows.length} rows
            {isTruncated && ' (capped at 100)'}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder="Filter results…"
              aria-label="Filter query results"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setPage(1);
              }}
              className="pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 bg-white focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 outline-none text-slate-700"
            />
          </div>
          <button
            type="button"
            onClick={exportCSV}
            className="btn-secondary flex items-center gap-1.5 !py-1.5 !px-3 !text-xs"
          >
            <Download className="w-3.5 h-3.5 text-indigo-500" />
            Export CSV
          </button>
        </div>
      </div>

      {isTruncated && (
        <div className="mb-3 rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-800">
          Showing the first 100 rows (safety row cap reached). Add a filter or ask for a count/summary to inspect everything.
        </div>
      )}

      {/* Table */}
      <div className="overflow-x-auto rounded-xl border border-slate-200 max-h-96">
        <table className="w-full text-left data-table">
          <thead>
            <tr>
              {columns.map((col, i) => (
                <th
                  key={i}
                  aria-sort={
                    sortCol === i ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'
                  }
                >
                  <button
                    type="button"
                    onClick={() => toggleSort(i)}
                    className="flex items-center gap-1 font-semibold hover:text-indigo-600"
                  >
                    <span>{col}</span>
                    <ArrowUpDown className="w-3 h-3 opacity-60" />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="text-center py-6 text-slate-400 text-sm !font-sans">
                  No rows match your filter.
                </td>
              </tr>
            ) : (
              pageRows.map((row, ri) => (
                <tr key={ri}>
                  {row.map((cell, ci) => (
                    <td key={ci}>
                      {cell === null
                        ? <span className="text-slate-300 italic text-xs">NULL</span>
                        : String(cell)}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex items-center justify-between mt-3 text-xs text-slate-500">
          <span>
            Page {safePage} of {totalPages} ({sortedRows.length} matching rows)
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={safePage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="btn-secondary !py-1 !px-2 !text-xs disabled:opacity-40"
              aria-label="Previous page"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="btn-secondary !py-1 !px-2 !text-xs disabled:opacity-40"
              aria-label="Next page"
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
