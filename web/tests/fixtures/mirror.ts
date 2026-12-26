import type { BrowserContext, Page } from '@playwright/test'

/** An archive that has nothing, so that lookups go on to the official API without a real request. */
export function emptyMirror(target: Page | BrowserContext) {
  return target.route('https://mirrulations.s3.amazonaws.com/**', (route) =>
    route.fulfill({
      headers: { 'Access-Control-Allow-Origin': '*' },
      contentType: 'application/xml',
      body: '<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>',
    }),
  )
}
