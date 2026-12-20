import { defineConfig } from '@playwright/test'

const url = 'http://127.0.0.1:4173/regulations-public-comments/explorer/'
export default defineConfig({
  testDir: './tests',
  testMatch: '*.spec.ts',
  use: {
    baseURL: url,
    actionTimeout: 7000,
    launchOptions: { executablePath: process.env.EXPLORER_CHROMIUM },
  },
  webServer: {
    command:
      'npm run build && vite preview --bypass-lock --host 127.0.0.1 --port 4173 --strictPort --base /regulations-public-comments/explorer/',
    url,
  },
})
