import { expect, test } from '@playwright/test'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { readSnapshot } from '../src/snapshot'

test('discovery opens a verified featured analysis and keeps it available when preparing a full refresh', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const bytes = await readFile('tests/fixtures/snapshot.json')
  const snapshot = readSnapshot(JSON.parse(bytes.toString()))
  const checksum = createHash('sha256').update(bytes).digest('hex')
  const url = snapshot.source!
  const id = url.split('/').at(-1)!
  await page.route('**/featured.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        datasets: [
          {
            id: 'water',
            document: id,
            title: snapshot.title,
            agency: 'SYN',
            date: snapshot.snapshot,
            records: snapshot.records.length,
            insight: 'A fictional example with repeated wording.',
            sha256: checksum,
          },
        ],
      },
    }),
  )
  await page.route(`**/featured/water-${checksum}.json`, (route) => route.fulfill({ body: bytes }))
  await page.route('**/discovery.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        generatedAt: '2025-05-01T12:00:00Z',
        endExclusive: '2025-05-01',
        candidateCount: 1,
        categories: {
          active: [{ id, url, title: snapshot.title, agency: 'SYN', scope: 'document', total: 3, recent: 3 }],
          emerging: [],
          repeated: [],
          diverse: [],
        },
      },
    }),
  )
  await page.goto('./')
  await expect(page.getByText(/3 comments posted/)).toBeVisible()
  await expect(page.getByText(/Feed may be out of date/)).toBeVisible()
  await page.getByRole('button', { name: 'Emerging', exact: true }).click()
  await expect(page.getByText('No discussions qualified for this category.')).toBeVisible()
  await page.getByRole('button', { name: 'Active', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Open example' })).toHaveCount(0)
  await page.getByRole('button', { name: snapshot.title, exact: true }).click()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page).toHaveURL(/featured=water/)
  await page.reload()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  await page.getByRole('button', { name: 'Get latest full dataset' }).click()
  await expect(page.getByRole('button', { name: 'Confirm collection' })).toBeDisabled()
  await expect(page.getByText('Download comments', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('a ranked discussion starts loading its comments without using the lookup form', async ({ page }) => {
  test.setTimeout(90_000)
  const document = 'EPA-HQ-2024-0001-0001'
  const comment = 'EPA-HQ-2024-0001-1234'
  const title = 'Water monitoring for public systems'
  const text = 'Water tests should be available for the public to read.'
  await page.route('**/featured.json', (route) => route.fulfill({ status: 404 }))
  await page.route('**/discovery.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        generatedAt: new Date().toISOString(),
        endExclusive: '2025-05-01',
        candidateCount: 1,
        categories: {
          active: [
            {
              id: document,
              url: `https://www.regulations.gov/document/${document}`,
              title,
              agency: 'EPA',
              scope: 'document',
              total: 25,
              recent: 25,
            },
          ],
          emerging: [],
          repeated: [],
          diverse: [],
        },
      },
    }),
  )
  await page.route('https://api.regulations.gov/v4/**', async (route) => {
    const headers = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'X-Api-Key',
      'Access-Control-Allow-Methods': 'GET, OPTIONS',
    }
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
    expect(route.request().headers()['x-api-key']).toBe('DEMO_KEY')
    const url = new URL(route.request().url())
    if (url.pathname === `/v4/documents/${document}`) {
      return route.fulfill({
        headers,
        json: {
          data: {
            id: document,
            type: 'documents',
            attributes: { title, objectId: 'internal', docketId: 'EPA-HQ-2024-0001' },
          },
        },
      })
    }
    if (url.pathname === '/v4/comments') {
      expect(url.searchParams.get('filter[commentOnId]')).toBe('internal')
      return route.fulfill({
        headers,
        json: {
          data: [{ id: comment, type: 'comments', attributes: { lastModifiedDate: '2025-04-29T00:00:00Z' } }],
          meta: {
            totalElements: 1,
            pageNumber: 1,
            totalPages: 1,
            lastPage: true,
            firstPage: true,
            pageSize: 250,
          },
        },
      })
    }
    expect(url.pathname).toBe(`/v4/comments/${comment}`)
    return route.fulfill({
      headers,
      json: {
        data: {
          id: comment,
          type: 'comments',
          attributes: { comment: text, postedDate: '2025-04-29T00:00:00Z' },
        },
      },
    })
  })
  await page.goto('./')
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await expect(page.getByRole('button', { name: 'Find regulation', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Open example' })).toHaveCount(0)
  await page.getByRole('button', { name: title, exact: true }).click()
  await expect(page.getByRole('heading', { name: title })).toBeVisible({ timeout: 35_000 })
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page.getByText(text, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Get latest full dataset' }).click()
  await expect(page.getByRole('button', { name: 'Confirm collection' })).toBeDisabled()
  await expect(page.getByText(text, { exact: true })).toBeVisible()
})
