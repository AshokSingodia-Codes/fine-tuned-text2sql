import { defineConfig } from '@playwright/test';
import fs from 'node:fs';

const winChrome = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const useWinChrome = process.platform === 'win32' && fs.existsSync(winChrome);

export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://127.0.0.1:8765',
    headless: true,
    viewport: { width: 1366, height: 900 },
    ...(useWinChrome ? { channel: 'chrome' } : {}),
  },
});
