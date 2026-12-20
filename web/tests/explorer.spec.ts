import { expect, test } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import type { Page, TestInfo } from '@playwright/test'

async function capture(page: Page, info: TestInfo, name: string) {
  if (process.env.EXPLORER_SCREENSHOTS) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: `${process.env.EXPLORER_SCREENSHOTS}/${name}.png`, fullPage: true })
  }
  const overflows = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(overflows, `${name} at ${info.project.name || 'default'} viewport`).toBe(false)
}

test('desktop analytical views, synchronized filters, original records, and downloads', async ({
  page,
}, info) => {
  await page.goto('./')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
  await capture(page, info, 'opening')
  await page.getByRole('button', { name: 'Open example' }).click()
  await expect(
    page.getByRole('heading', { name: '30 of 37 comments with text share repeated wording' }),
  ).toBeVisible()
  await expect(page.getByText('Chart options')).toBeVisible()
  await expect(page.getByLabel('Bin width')).toBeHidden()
  await capture(page, info, 'overview')
  await page.getByRole('button', { name: 'View 16 submissions' }).click()
  await expect(page.getByRole('heading', { name: 'Representative comment' })).toBeFocused()
  await expect(page.getByText('SAMPLE-001', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Overview', exact: true }).click()
  await page.getByRole('button', { name: /^2025-04-06: 5 total/ }).click()
  await expect(page.getByRole('button', { name: /^2025-04-06: 5 total/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByRole('button', { name: /^2025-04-05: 4 total/ })).toBeVisible()
  await page.getByRole('button', { name: 'Repeated messages', exact: true }).click()
  const group = page.getByRole('button', { name: /require a 60-day notice.*2 · 40%/ })
  await group.click()
  await expect(page.getByText('5 of 40 loaded records')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Example from the full group' })).toBeFocused()
  await expect(page.getByRole('heading', { name: 'Matching submissions (2)' })).toBeVisible()
  await page.getByRole('button', { name: 'Filter by this group' }).click()
  await expect(page.getByText('2 of 40 loaded records')).toBeVisible()
  await expect(group).toBeVisible()
  await capture(page, info, 'form-letters')
  await page.getByRole('button', { name: /Remove date filter/ }).click()
  await expect(page.getByText('16 of 40 loaded records')).toBeVisible()
  await page.getByRole('button', { name: 'Clear all' }).click()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await expect(page.getByText('10 distinct messages · Illustrative projection')).toBeVisible()
  await capture(page, info, 'topics')
  const canvas = page.locator('canvas')
  const box = (await canvas.boundingBox())!
  await canvas.click({
    position: {
      x: box.width / 2 + (0.21 - 0.5) * (box.width - 44),
      y: box.height / 2 + (0.24 - 0.5) * (box.height - 36),
    },
  })
  await expect(page.getByRole('heading', { name: 'Inspected message' })).toBeVisible()
  await expect(page.getByText('40 of 40 loaded records')).toBeVisible()
  await expect(page.getByText('10 distinct messages · Illustrative projection')).toBeVisible()
  await page.getByRole('button', { name: 'Filter by this topic' }).click()
  await expect(page.getByText('18 of 40 loaded records')).toBeVisible()
  await page.getByText('Map message list (10)', { exact: true }).click()
  await expect(
    page.getByRole('button', { name: /Please require a 60-day notice/, exact: false }),
  ).toHaveAttribute('aria-pressed', 'true')
  await page.getByLabel('Count by').selectOption({ label: 'All submissions' })
  await expect(page.getByText('Ranked by share of 37 submissions')).toBeVisible()
  await page.getByRole('button', { name: 'Clear all' }).click()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page.getByRole('button', { name: 'bill assistance', exact: true }).click()
  await expect(page.getByText(/4 ranked example submissions shown in 3 results/)).toBeVisible()
  await expect(page.getByText('SAMPLE-006', { exact: true })).toBeVisible()
  await page.getByText('1 more matching submission', { exact: true }).click()
  await expect(page.getByText('SAMPLE-001', { exact: true })).toBeVisible()
  await capture(page, info, 'comments')
  await page.getByText('Download 4 search results', { exact: true }).click()
  let pending = page.waitForEvent('download')
  await page.locator('.result-download').getByRole('button', { name: 'JSON' }).click()
  let file = await pending
  expect(file.suggestedFilename()).toBe('public-comments-search.json')
  expect(
    JSON.parse(await readFile((await file.path())!, 'utf8')).map(
      (record: { commentId: string }) => record.commentId,
    ),
  ).toEqual(['SAMPLE-006', 'SAMPLE-036', 'SAMPLE-031', 'SAMPLE-001'])
  await page.getByText('Download comments', { exact: true }).click()
  await expect(page.getByText('Current selection · 40 records')).toBeVisible()
  pending = page.waitForEvent('download')
  await page.locator('.dataset-head').getByRole('button', { name: 'JSON' }).click()
  file = await pending
  expect(JSON.parse(await readFile((await file.path())!, 'utf8'))).toHaveLength(40)
  await page.getByLabel('Search inline text').fill('budget worksheet')
  await expect(page.getByText('Smart search in this preview supports only the examples above.')).toBeVisible()
  await page.getByRole('button', { name: 'Search all comment text' }).click()
  await expect(page.getByLabel('Search inline text')).toHaveValue('budget worksheet')
  await expect(page.getByText('SAMPLE-006', { exact: true })).toBeVisible()
  await page.getByLabel('Search inline text').fill('not in fixture')
  await expect(page.getByText('No comments match this search and selection.')).toBeVisible()
})

test('mobile imports, key onboarding, collection recovery and error states', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./')
  await capture(page, info, 'mobile-opening')
  await page.getByRole('button', { name: 'Demo mode' }).click()
  await page.getByLabel('API key', { exact: true }).fill('x')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('alert')).toContainText('format check')
  await page.getByLabel('API key', { exact: true }).fill('sample_key_123')
  await page.getByLabel('Remember preview connection').check()
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('button', { name: 'Preview connected' })).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('public-comment-explorer.preview-key'))).toBe(
    'connected',
  )
  await page.reload()
  await page.getByRole('button', { name: 'Preview connected' }).click()
  await page.getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Demo mode' }).click()
  await page.evaluate(() => {
    Storage.prototype.setItem = () => {
      throw new Error('Storage denied')
    }
  })
  await page.getByRole('button', { name: 'Demo mode' }).click()
  await page.getByLabel('API key', { exact: true }).fill('sample_key_123')
  await page.getByLabel('Remember preview connection').check()
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('alert')).toContainText('Local storage is unavailable')
  await page.getByRole('button', { name: 'Preview connected' }).click()
  await page.getByLabel('Docket ID, document ID').fill('EPA-HQ-2024-0001-0002')
  await page.getByRole('button', { name: 'Resolve record' }).click()
  await expect(page.getByLabel('Collection scope')).toHaveValue('docket')
  await page.getByLabel('Preview behavior').selectOption('offline')
  await page.getByRole('button', { name: 'Start preview collection' }).click()
  await expect(page.getByText('Simulated offline connection.', { exact: false })).toBeVisible()
  await page.getByLabel('Preview behavior').selectOption('rate-limit')
  await page.getByRole('button', { name: 'Start preview collection' }).click()
  await expect(page.getByRole('button', { name: 'Pause collection' })).toBeVisible()
  await expect(page.getByText(/Simulated 429 rate limit/)).toBeVisible()
  await expect(page.getByText('Partial collection', { exact: false })).toBeVisible()
  await expect(page.getByRole('status')).toContainText('16 collected so far')
  await capture(page, info, 'mobile-partial-error')
  await page.getByText('Download comments', { exact: true }).click()
  await expect(page.getByText('Current selection · 16 partial records')).toBeVisible()
  const partial = page.waitForEvent('download')
  await page.locator('.dataset-head').getByRole('button', { name: 'CSV' }).click()
  expect((await partial).suggestedFilename()).toBe('public-comments-selection-partial.csv')
  await page.getByText('Download comments', { exact: true }).click()
  await page.getByRole('button', { name: 'Search collected comments' }).click()
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeFocused()
  await expect(page.getByLabel('Search mode')).toHaveValue('exact')
  await page.getByLabel('Search inline text').fill('budget worksheet')
  await expect(page.getByText('SAMPLE-006', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Resume collection' }).click()
  await page.getByRole('button', { name: 'Pause collection' }).click()
  await expect(page.getByText(/Preview paused/)).toBeVisible()
  await page.getByRole('button', { name: 'Resume collection' }).click()
  await expect(page.getByText('40 of 40 loaded records')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Pause collection' })).toBeHidden()
  await expect(page.getByLabel('Search mode')).toHaveValue('exact')
  await expect(page.getByText('SAMPLE-006', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await capture(page, info, 'mobile-topics')
  await expect(page.getByRole('button', { name: 'Zoom in' })).toBeHidden()
  await page.getByRole('link', { name: 'Jump to topic list' }).press('Enter')
  const topicList = page.getByRole('heading', { name: 'Topics in this selection' })
  await expect(topicList).toBeFocused()
  await expect(topicList).toBeInViewport()
  await page.getByRole('button', { name: /rate increases · advance notice/ }).click()
  await expect(page.getByRole('heading', { name: /rate increases · advance notice/ })).toBeFocused()
  await expect(page.getByText('40 of 40 loaded records')).toBeVisible()
  await page.getByRole('button', { name: 'View 18 matching comments' }).click()
  await expect(page.getByText('18 of 40 loaded records')).toBeVisible()
  await page.getByRole('button', { name: 'Public Comment Explorer', exact: true }).click()
  await page.getByLabel('Preview behavior').selectOption('model-unavailable')
  await page.getByRole('button', { name: 'Start preview collection' }).click()
  await expect(page.getByText(/Simulated model unavailable/)).toBeVisible()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.getByLabel('Search mode')).toHaveValue('exact')

  const input = page.locator('input[type=file]')
  await input.setInputFiles({
    name: 'attachments.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'commentId,comment,attachmentCount,commentOnDocumentId\nTEST-1,,2,DOC-1\nTEST-2,,0,DOC-2\n',
    ),
  })
  await expect(page.getByText(/Metadata only/)).toBeVisible()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page.getByText('Filter comments', { exact: true }).click()
  await page.getByRole('combobox', { name: 'Attachments', exact: true }).selectOption('yes')
  await expect(page.getByText('1 of 2 loaded records')).toBeVisible()
  await expect(page.getByText('2 attachments', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Official comment' })).toHaveCount(0)
  await page.getByLabel('Parent document').selectOption('DOC-2')
  await expect(page.getByText('0 of 2 loaded records')).toBeVisible()
  await page.getByRole('button', { name: 'Clear all' }).click()
  await expect(page.getByText('2 of 2 loaded records')).toBeVisible()
  await input.setInputFiles({ name: 'empty.json', mimeType: 'application/json', buffer: Buffer.from('[]') })
  await expect(page.getByText('0 of 0 loaded records')).toBeVisible()
  await capture(page, info, 'mobile-empty')
})

test('editing collection parameters clears a pending confirmation', async ({ page }) => {
  const errors: Error[] = []
  page.on('pageerror', (error) => errors.push(error))
  await page.goto('./')
  await page.getByLabel('Docket ID, document ID').fill('EPA-HQ-2024-0001-0002')
  await page.getByRole('button', { name: 'Resolve record' }).click()
  const limit = page.getByLabel('Record limit')
  const start = page.getByRole('button', { name: 'Start preview collection' })
  const confirm = page.getByRole('button', { name: 'Confirm preview collection' })
  await limit.fill('501')
  await start.click()
  await expect(confirm).toBeVisible()
  await limit.clear()
  await expect(start).toBeVisible()
  await limit.fill('502')
  await start.click()
  await expect(confirm).toBeVisible()
  await page.getByLabel('Collection scope').selectOption('document')
  await expect(start).toBeVisible()
  expect(errors).toEqual([])
})
