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
  await page.getByRole('button', { name: 'Explore analysis' }).click()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  await expect(page).toHaveURL(/featured=water/)
  await page.reload()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  await page.getByRole('button', { name: 'Get latest full dataset' }).click()
  await expect(page.getByRole('button', { name: 'Confirm collection' })).toBeDisabled()
  await expect(page.getByText('Download comments', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
