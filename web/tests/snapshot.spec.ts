import { expect, test } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { readSnapshot } from '../src/snapshot'

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => localStorage.setItem('public-comment-explorer.instructions-seen.v1', '1'))
})

test('published snapshot opens and exports without starting Python or calling the API', async ({ page }) => {
  test.skip(
    process.env.EXPLORER_TEST_SNAPSHOT !== '1',
    'Stage a reviewed snapshot before running this probe.',
  )
  await page.setViewportSize({ width: 390, height: 844 })
  const background: string[] = []
  page.on('request', (request) => {
    if (/\/runtime\/|api\.regulations\.gov/.test(request.url())) background.push(request.url())
  })
  const response = page.waitForResponse((reply) => new URL(reply.url()).pathname.endsWith('/example.json'))
  await page.goto('./')
  await page.getByRole('button', { name: 'Open public snapshot' }).click()
  const dataset = readSnapshot(await (await response).json())
  await expect(page.getByRole('heading', { name: dataset.title })).toBeVisible()
  await expect(page.getByRole('link', { name: /Requested official record/ })).toHaveAttribute(
    'href',
    dataset.source!,
  )
  const group = dataset.messages
    .filter((message) => message.groupId)
    .sort((a, b) => b.members.length - a.members.length)[0]
  await page.getByRole('button', { name: new RegExp(`View ${group.members.length} submissions`) }).click()
  await expect(page.getByRole('heading', { name: 'Representative comment' })).toBeVisible()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await expect(
    page.getByText(new RegExp(`distinct messages · ${dataset.projection} projection`)),
  ).toBeVisible()
  await page.getByRole('button', { name: /^(?:Comments|Records)$/ }).click()
  const original = dataset.records.find((record) => record.id === group.representative)!
  const phrase = /[A-Za-z]{4,}/.exec(original.text!)?.[0] ?? original.text!.trim().slice(0, 3)
  await page.getByLabel('Search inline text').fill(phrase)
  const expected = dataset.records.filter((record) =>
    record.text?.toLowerCase().includes(phrase.toLowerCase()),
  )
  await expect(page.locator('.results-head p strong')).toHaveText(String(expected.length))
  expect(expected.length).toBeGreaterThan(0)
  await page.getByText('Export', { exact: true }).click()
  const pending = page.waitForEvent('download')
  await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption('json')
  await page.getByRole('button', { name: /^Download .* submissions?$/ }).click()
  const download = await pending
  expect(JSON.parse(await readFile((await download.path())!, 'utf8'))).toHaveLength(expected.length)
  expect(background).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('published snapshot keeps its analysis through Smart search failure and retry', async ({ page }) => {
  test.skip(process.env.EXPLORER_TEST_SNAPSHOT_SMART !== '1', 'Set EXPLORER_TEST_SNAPSHOT_SMART=1.')
  test.setTimeout(120_000)
  await page.route('**/runtime/*/manifest.json', (route) => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('./')
  await page.getByRole('button', { name: 'Open public snapshot' }).click()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  const map = page.getByText(/distinct messages · (UMAP|PCA) projection/)
  await expect(map).toBeVisible()
  const caption = await map.textContent()
  await page.getByRole('button', { name: /^(?:Comments|Records)$/ }).click()
  const enable = page.getByRole('button', { name: 'Enable Smart search' })
  await enable.click()
  await expect(page.getByText(/runtime assets are unavailable/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Restart analysis' })).toHaveCount(0)
  await expect(page.getByLabel('Search mode')).toHaveValue('exact')

  const started = performance.now()
  await enable.click()
  await expect(page.getByLabel('Search mode')).toHaveValue('smart', { timeout: 85_000 })
  console.log(`Snapshot Smart search setup: ${Math.round(performance.now() - started)} ms.`)
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await expect(map).toHaveText(caption!)
})
