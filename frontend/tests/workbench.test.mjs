import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildCsvString,
  clearSessionSecrets,
  getSessionSecret,
  loadLocalFeedback,
  mapFriendlyError,
  paginateRows,
  saveLocalFeedback,
  setSessionSecret,
  sortRows,
} from '../src/utils/workbenchUtils.js';

test('mapFriendlyError classifies blocked, timeout, connection, and model errors', () => {
  assert.equal(mapFriendlyError(['DROP TABLE blocked by AST'], 200).title, 'Query blocked for safety');
  assert.equal(mapFriendlyError(['Query generation timed out'], 504).title, 'Query timed out');
  assert.equal(mapFriendlyError(['Upstream vLLM unavailable'], 503).title, 'Model unavailable');
  assert.equal(mapFriendlyError(['Network Error'], null).title, 'Connection lost');
});

test('sortRows and paginateRows handle numeric, string, and null values', () => {
  const rows = [
    ['Charlie', 10],
    ['Alice', 2],
    ['Bob', null],
  ];
  const asc = sortRows(rows, 1, 'asc');
  assert.deepEqual(asc.map((r) => r[0]), ['Alice', 'Charlie', 'Bob']);

  const many = Array.from({ length: 30 }, (_, i) => [i + 1]);
  const p2 = paginateRows(many, 2, 25);
  assert.equal(p2.totalPages, 2);
  assert.equal(p2.items.length, 5);
  assert.equal(p2.items[0][0], 26);
});

test('buildCsvString escapes quotes, commas, and nulls', () => {
  const csv = buildCsvString(['Name', 'Note'], [['AC/DC', 'Rock, "Classic"'], ['Test', null]]);
  assert.equal(csv, 'Name,Note\nAC/DC,"Rock, ""Classic"""\nTest,');
});

test('saveLocalFeedback and loadLocalFeedback persist locally', () => {
  const store = new Map();
  const mockStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
  };
  saveLocalFeedback({ requestId: 'r1', question: 'q1', rating: -1 }, mockStorage);
  const loaded = loadLocalFeedback(mockStorage);
  assert.equal(loaded.length, 1);
  assert.equal(loaded[0].requestId, 'r1');
});

test('sessionStorage keys enforce short TTL and never use localStorage', () => {
  const store = new Map();
  const mockSession = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
    removeItem: (k) => store.delete(k),
  };
  setSessionSecret('t2s_admin_key', 'adm_secret', mockSession, 1000, 5000);
  assert.equal(getSessionSecret('t2s_admin_key', mockSession, 2000), 'adm_secret');
  assert.equal(getSessionSecret('t2s_admin_key', mockSession, 7000), '');

  setSessionSecret('t2s_api_key', 'api_secret', mockSession, 1000, 5000);
  clearSessionSecrets(['t2s_api_key', 't2s_admin_key'], mockSession);
  assert.equal(getSessionSecret('t2s_api_key', mockSession, 2000), '');
});
