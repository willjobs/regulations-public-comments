import { defineConfig } from '@playwright/test'

const url = 'http://127.0.0.1:4173/regulations-public-comments/explorer/'
const browser = process.env.EXPLORER_BROWSER ?? 'chromium'
if (browser !== 'chromium' && browser !== 'firefox' && browser !== 'webkit') {
  throw new Error('EXPLORER_BROWSER must be chromium, firefox, or webkit.')
}
const deployed = process.env.EXPLORER_BASE_URL
export default defineConfig({
  testDir: './tests',
  testMatch: '*.spec.ts',
  use: {
    baseURL: deployed || url,
    browserName: browser,
    actionTimeout: 7000,
    launchOptions: { executablePath: browser === 'chromium' ? process.env.EXPLORER_CHROMIUM : undefined },
  },
  webServer: deployed
    ? undefined
    : {
        command:
          'npm run build && vite preview --bypass-lock --host 127.0.0.1 --port 4173 --strictPort --base /regulations-public-comments/explorer/',
        url,
      },
})
