import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildCsvString,
  loadLocalFeedback,
  mapFriendlyError,
  paginateRows,
  saveLocalFeedback,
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
