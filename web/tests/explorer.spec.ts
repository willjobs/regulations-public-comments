import { expect, test } from '@playwright/test'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import type { Page, TestInfo } from '@playwright/test'
import { emptyMirror } from './fixtures/mirror'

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
  await expect(page.getByRole('link', { name: 'About', exact: true })).toHaveAttribute('href', './about/')
  await capture(page, info, 'opening')
  await page.getByRole('button', { name: 'Open example' }).click()
  await expect(
    page.getByText('30 of 37 comments with inline text belong to a repeated-wording group.'),
  ).toBeVisible()
  await expect(page.getByText('Chart options')).toBeVisible()
  await expect(page.getByLabel('Bar width')).toBeHidden()
  await capture(page, info, 'overview')
  await page.getByRole('button', { name: /View 16 comments/ }).click()
  await expect(page.getByRole('heading', { name: 'Representative comment' })).toBeFocused()
  await expect(page.getByText('SAMPLE-001', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Overview', exact: true }).click()
  await page.getByRole('button', { name: /^Apr 6, 2025: 5 total/ }).click()
  await expect(page.getByRole('button', { name: /^Apr 6, 2025: 5 total/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByRole('button', { name: /^Apr 5, 2025: 4 total/ })).toBeVisible()
  await page.getByRole('button', { name: /^(?:Repeated wording|Wording)$/ }).click()
  const group = page.getByRole('button', { name: /require a 60-day notice.*2 · 40%/ })
  await group.click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('5 of 40 loaded comments'),
  ).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Example from the full group' })).toBeFocused()
  await expect(page.getByRole('heading', { name: 'Matching comments (2)' })).toBeVisible()
  await page.getByRole('button', { name: 'Filter by this group' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('2 of 40 loaded comments'),
  ).toBeVisible()
  await expect(group).toBeVisible()
  await capture(page, info, 'form-letters')
  await page.getByRole('button', { name: /Remove date filter/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('16 of 40 loaded comments'),
  ).toBeVisible()
  await page
    .getByLabel('Active filters', { exact: true })
    .getByRole('button', { name: 'Clear filters' })
    .click()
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
  await expect(page.getByText('This one stands for 16 comments with repeated wording.')).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('40 of 40 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText('10 distinct messages · Illustrative projection')).toBeVisible()
  await page.getByRole('button', { name: 'Filter by this topic' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('18 of 40 loaded comments'),
  ).toBeVisible()
  await page.getByText('Map message list (10)', { exact: true }).click()
  await expect(
    page.getByRole('button', { name: /Please require a 60-day notice/, exact: false }),
  ).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Comments with text', exact: true }).click()
  await expect(page.getByText('Ranked by share of 37 comments')).toBeVisible()
  await page
    .getByLabel('Active filters', { exact: true })
    .getByRole('button', { name: 'Clear filters' })
    .click()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page.getByRole('button', { name: 'bill assistance', exact: true }).click()
  await expect(
    page.getByText(/4 ranked example comments · 3 results with similar wording grouped/),
  ).toBeVisible()
  await expect(page.getByText('SAMPLE-006', { exact: true })).toBeVisible()
  await page.getByText('1 more matching comment', { exact: true }).click()
  await expect(page.getByText('SAMPLE-001', { exact: true })).toBeVisible()
  await capture(page, info, 'comments')
  await page.getByText('Export 4 search matches', { exact: true }).click()
  let pending = page.waitForEvent('download')
  await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption('json')
  await page.getByRole('button', { name: 'Download 4 comments' }).click()
  let file = await pending
  expect(file.suggestedFilename()).toBe('public-comments-search.json')
  expect(
    JSON.parse(await readFile((await file.path())!, 'utf8')).map(
      (record: { commentId: string }) => record.commentId,
    ),
  ).toEqual(['SAMPLE-006', 'SAMPLE-036', 'SAMPLE-031', 'SAMPLE-001'])
  await page.getByText('Export', { exact: true }).click()
  await page.getByRole('radio', { name: '40 loaded comments' }).check()
  pending = page.waitForEvent('download')
  await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption('json')
  await page.getByRole('button', { name: /^Download .* comments?$/ }).click()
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

const docket = 'EPA-HQ-2024-0001'
const documentId = docket + '-0001'
const id = (n: number) => `${documentId}-${String(n).padStart(4, '0')}`
const repeated = 'Please require water quality testing and publish the results in a public report.'

async function api(page: Page, previewCap = false) {
  let fail = true
  let holdSecond: (() => Promise<void>) | undefined
  const fetched: string[] = []
  await emptyMirror(page)
  await page.route('https://api.regulations.gov/v4/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const key = request.headers()['x-api-key']
    expect(url.searchParams.has('api_key')).toBe(false)
    const cors = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'X-Api-Key',
      'Access-Control-Allow-Methods': 'GET, OPTIONS',
    }
    const respond = (json: object, status = 200) => route.fulfill({ status, headers: cors, json })
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors })
    if (key === 'invalid_key_for_fixture') return respond({}, 403)
    const path = url.pathname
    if (path.startsWith('/v4/documents/')) {
      return respond({
        data: {
          id: path.split('/').at(-1),
          type: 'documents',
          attributes: {
            title: 'Synthetic water monitoring rule',
            docketId: docket,
            objectId: 'doc-internal-1',
          },
        },
      })
    }
    if (path.startsWith('/v4/dockets/'))
      return respond({
        data: {
          id: path.split('/').at(-1),
          type: 'dockets',
          attributes: { dkAbstract: 'The agency proposes a reporting change.' },
        },
      })
    if (path === '/v4/comments') {
      expect(url.searchParams.get('filter[commentOnId]')).toBe('doc-internal-1')
      const count = previewCap ? 10 : 4
      return respond({
        data: Array.from({ length: count }, (_, index) => index + 1).map((n) => ({
          type: 'comments',
          id: id(n),
          attributes: { lastModifiedDate: '2024-05-02T00:00:00Z' },
        })),
        meta: {
          totalElements: count,
          pageNumber: 1,
          totalPages: 1,
          lastPage: true,
          firstPage: true,
          pageSize: 250,
          numberOfElements: count,
        },
      })
    }
    const record = path.split('/').at(-1)!
    fetched.push(record)
    if (previewCap && record !== id(1)) return respond({}, 404)
    if (record === id(2) && fail) {
      fail = false
      return respond({}, 429)
    }
    if (record === id(2) && holdSecond) {
      const wait = holdSecond
      holdSecond = undefined
      await wait()
      return route.abort().catch(() => {})
    }
    if (record === id(3)) return respond({}, 404)
    if (record === id(4))
      return respond({ errors: [{ status: '500', detail: 'Incorrect result size' }] }, 500)
    return respond({
      data: {
        type: 'comments',
        id: record,
        attributes: { postedDate: '2024-05-02T00:00:00Z', comment: repeated, title: record },
        relationships: { attachments: { data: [] } },
      },
      included: [],
    })
  })
  return {
    fetched,
    delaySecond() {
      let started!: () => void
      let release!: () => void
      const pending = new Promise<void>((resolve) => {
        started = resolve
      })
      const hold = new Promise<void>((resolve) => {
        release = resolve
      })
      holdSecond = () => {
        started()
        return hold
      }
      return { pending, release }
    },
  }
}

test.describe('iPhone docket lookup', () => {
  test.use({
    userAgent:
      'Mozilla/5.0 (iPhone; CPU iPhone OS 27_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.0 Mobile/15E148 Safari/604.1',
    viewport: { width: 390, height: 844 },
  })

  test('recovers from a fatal worker error and opens the IRS document', async ({ page }) => {
    const document = 'IRS-2026-1321-0206'
    const title = 'Synthetic IRS document'
    await emptyMirror(page)
    await page.route(`https://api.regulations.gov/v4/documents/${document}`, (route) => {
      const headers = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Headers': 'X-Api-Key',
        'Access-Control-Allow-Methods': 'GET, OPTIONS',
      }
      if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
      return route.fulfill({ headers, json: { data: { attributes: { title, docketId: 'IRS-2026-1321' } } } })
    })
    await page.route('https://api.regulations.gov/v4/dockets/IRS-2026-1321', (route) =>
      route.fulfill({ status: 404, headers: { 'Access-Control-Allow-Origin': '*' }, json: {} }),
    )
    await page.route(
      '**/runtime/*/pyodide.mjs',
      (route) =>
        route.fulfill({
          contentType: 'application/javascript',
          body: `export async function loadPyodide() {
            return {
              loadPackage() {}, runPythonAsync() {}, runPython() {},
              globals: {
                set() {},
                get() {
                  return {
                    callPromising() {
                      throw new Error('JavaScript frames found between WebAssembly.Suspending and WebAssembly.promising')
                    },
                    destroy() {}
                  }
                }
              }
            }
          }`,
        }),
      { times: 1 },
    )
    await page.goto('./')
    test.skip(!(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)))
    await page.getByLabel('enter a docket ID').fill(document)
    const open = page.getByRole('button', { name: 'Search →' })
    await open.click()
    await expect(page.getByRole('alert')).toContainText('Retry to start a fresh worker')
    await open.click()
    await expect(page.getByText(title)).toBeVisible({ timeout: 30_000 })
  })
})

test('actual wheel handles key rejection, 429, persisted restart and missing detail', async ({ page }) => {
  test.setTimeout(90_000)
  const { fetched, delaySecond } = await api(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/runtime/*/manifest.json', (route) => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('./')
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.getByRole('button', { name: 'Menu', exact: true }).click()
  await page.getByRole('button', { name: 'API key', exact: true }).click()
  await page.getByLabel('API key', { exact: true }).fill('invalid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('alert')).toContainText('runtime assets are unavailable')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('alert')).toContainText('rejected the API key', { timeout: 30_000 })
  await page.getByLabel('API key', { exact: true }).fill('valid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await page.getByRole('button', { name: 'Menu', exact: true }).click()
  await expect(page.getByRole('button', { name: 'API key connected' })).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('public-comment-explorer.api-key.v1'))).toBeNull()
  await page.getByRole('button', { name: 'API key connected' }).click()
  await page.getByLabel('enter a docket ID').fill(documentId)
  await page.getByRole('button', { name: 'Search →' }).click()
  await expect(page.getByText('Synthetic water monitoring rule')).toBeVisible()
  await expect(page.getByLabel('Collection scope')).toHaveValue('docket')
  await page.locator('.load-options summary').click()
  await page.getByLabel('Collection scope').selectOption('document')
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Collect comments' }).click()
  await expect(page.getByText(/rate limit reached \(429\)/)).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  expect(fetched.filter((value) => value === id(1))).toHaveLength(1)
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(
    page.getByLabel('Search mode').getByRole('option', { name: /Keyword expression/ }),
  ).toHaveCount(1, { timeout: 30_000 })
  await page.getByLabel('Search mode').selectOption('fts')
  await expect(page.getByLabel('Search mode')).toHaveValue('fts')
  await page.getByRole('button', { name: 'Menu', exact: true }).click()
  await page.getByRole('button', { name: 'API key', exact: true }).click()
  await page.getByLabel('API key', { exact: true }).fill('valid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('button', { name: 'Disconnect' })).toBeVisible({ timeout: 30_000 })
  const delayed = delaySecond()
  try {
    await page.getByRole('button', { name: 'Resume collection' }).click()
    await delayed.pending
    await page.getByRole('button', { name: 'Disconnect' }).click()
    await expect(page.getByText(/Collection paused/)).toBeVisible()
  } finally {
    delayed.release()
  }
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Resume collection' }).click()
  await page.getByLabel('API key', { exact: true }).fill('valid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByRole('button', { name: 'Disconnect' })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Resume collection' }).click()
  await expect(page.getByText(/2 comment details were unavailable/)).toBeVisible({ timeout: 30_000 })
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('2 of 2 loaded comments'),
  ).toBeVisible()
  expect(fetched.filter((value) => value === id(1))).toHaveLength(1)
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page.getByLabel('Search mode')).toHaveValue('fts')
  await page.getByRole('button', { name: 'Overview', exact: true }).click()
  await expect(
    page.getByText('2 of 2 comments with inline text belong to a repeated-wording group.'),
  ).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.getByLabel('Search mode').getByRole('option', { name: 'Smart search' })).toBeEnabled({
    timeout: 40_000,
  })
  const modelTransfers: string[] = []
  page.context().on('request', (request) => {
    if (request.url().endsWith('model_quantized.onnx')) modelTransfers.push(request.url())
  })
  await page.reload()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.getByLabel('Search mode').getByRole('option', { name: 'Smart search' })).toBeEnabled({
    timeout: 40_000,
  })
  expect(modelTransfers).toHaveLength(0)
  await page.getByRole('button', { name: 'Clear saved collection' }).click()
  await page.reload()
  await expect(page.getByRole('button', { name: 'Resume collection' })).toHaveCount(0)
})

test('production worker runs FTS5, local MiniLM and projection on original imports', async ({ page }) => {
  test.setTimeout(120_000)
  const resources: string[] = []
  page.context().on('request', (request) => resources.push(request.url()))
  await page.goto('./')
  expect(resources.some((url) => url.includes('/runtime/'))).toBe(false)
  const corpus = await readFile('../examples/analytics/synthetic.json')
  const input = page.locator('input[type=file]')
  await input.setInputFiles({ name: 'synthetic.json', mimeType: 'application/json', buffer: corpus })
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  const mode = page.getByLabel('Search mode')
  await expect(mode.getByRole('option', { name: /Keyword expression/ })).toHaveCount(1, { timeout: 30_000 })
  await mode.selectOption('fts')
  await page.getByLabel('Search inline text').fill('wetland OR bus')
  await expect(page.getByText(/matching comments · .* results with similar wording grouped/)).toBeVisible()
  await expect(page.getByText('SYN-00', { exact: true }).first()).toBeVisible()
  expect(resources.some((url) => url.endsWith('regulations_public_comments-2.0.0-py3-none-any.whl'))).toBe(
    true,
  )
  await expect(mode.getByRole('option', { name: 'Smart search' })).toBeEnabled({ timeout: 60_000 })
  await mode.selectOption('smart')
  await page.getByLabel('Search inline text').fill('electric bus charging infrastructure')
  await expect(page.locator('.results-head').getByText(/ranked comments/)).toBeVisible({
    timeout: 30_000,
  })
  await expect(page.getByText('SYN-08', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await expect(page.locator('canvas')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('link', { name: 'Jump to topic list' })).toBeVisible()
  await page.getByText('Export', { exact: true }).click()
  const download = page.waitForEvent('download')
  await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption('csv')
  await page.getByRole('button', { name: /^Download .* comments?$/ }).click()
  const exportFile = await download
  const csv = await readFile((await exportFile.path())!, 'utf8')
  expect(csv).toContain('groupId')
  expect(csv).toContain('provenance')
  expect(csv).toContain('passage_count')
  expect(csv).not.toContain('indexed_record_ids')
  expect(csv).toContain('SYN-00')
})

test('an imported collection leads with its standout words', async ({ page }) => {
  test.setTimeout(90_000)
  const row = (n: number) => ({
    id: `SYN-2025-0001-${1000 + n}`,
    text: n % 2 ? `Reply ${n}: the lanterns by the pier went dark.` : `Reply ${n}: a ferry was late.`,
  })
  await page.goto('./')
  await page.locator('input[type=file]').setInputFiles({
    name: 'comments.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(Array.from({ length: 40 }, (_, n) => row(n)))),
  })
  await expect(page.getByText('Words that stand out')).toBeVisible({ timeout: 60_000 })
  await page.getByRole('button', { name: 'lanterns 50%' }).click()
  await expect(page.locator('.results-head').getByText(/^20 /)).toBeVisible()
})

test('mobile imports preserve attachments and empty datasets', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./')
  await capture(page, info, 'mobile-opening')
  const input = page.locator('input[type=file]')
  await input.setInputFiles({
    name: 'attachments.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'commentId,comment,attachmentCount,commentOnDocumentId\nTEST-1,,2,DOC-1\nTEST-2,,0,DOC-2\n',
    ),
  })
  await expect(page.getByText(/Metadata only/)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Overview' })).toContainText(/1\s*comments? with attachments/)
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page.getByRole('button', { name: /^Filters(?: · \d+)?$/ }).click()
  await page.getByRole('combobox', { name: 'Attachments', exact: true }).selectOption('yes')
  await page.getByRole('button', { name: /^View .* comments?$/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 2 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText('2 attachments', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Official comment' })).toHaveCount(0)
  await page.getByRole('button', { name: /^Filters(?: · \d+)?$/ }).click()
  await page.getByLabel('Parent document').selectOption('DOC-2')
  await page.getByRole('button', { name: /^View .* comments?$/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('0 of 2 loaded comments'),
  ).toBeVisible()
  await page
    .getByLabel('Active filters', { exact: true })
    .getByRole('button', { name: 'Clear filters' })
    .click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('2 of 2 loaded comments'),
  ).toBeVisible()
  await input.setInputFiles({ name: 'empty.json', mimeType: 'application/json', buffer: Buffer.from('[]') })
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('0 of 0 loaded comments'),
  ).toBeVisible()
  await capture(page, info, 'mobile-empty')
})

test('opening a reference does not download comments until the visitor chooses a preview', async ({
  page,
}) => {
  test.setTimeout(60_000)
  const { fetched } = await api(page, true)
  const modelTransfers: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('model_quantized.onnx')) modelTransfers.push(request.url())
  })
  await page.goto('./')
  test.skip(!(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)))
  await page.getByLabel('enter a docket ID').fill(documentId)
  await page.getByRole('button', { name: 'Search →' }).click()
  await page.locator('.load-options summary').click()
  await page.getByLabel('Collection scope').selectOption('document', { timeout: 30_000 })
  const summary = page.getByRole('complementary', { name: 'Docket summary' })
  await expect(summary).toContainText('The agency proposes a reporting change.')
  await expect(summary.getByRole('link')).toHaveAttribute(
    'href',
    `https://www.regulations.gov/docket/${docket}`,
  )
  expect(fetched).toEqual([])
  await expect(page.getByRole('button', { name: 'Collect comments', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Preview a few comments' }).click()
  const progress = page.getByRole('region', { name: 'Collection progress' })
  await expect(summary).toBeVisible()
  await expect(progress).toContainText('1 comment loaded · The free preview reached its request limit.')
  await expect(progress.getByRole('link', { name: 'Continue reading on Regulations.gov' })).toHaveAttribute(
    'href',
    `https://www.regulations.gov/document/${documentId}`,
  )
  await expect(progress.getByRole('button', { name: 'Resume preview' })).toHaveCount(0)
  await expect(page.getByText('10 API-reported public comments on this document')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run Smart search and topics' })).toBeVisible({
    timeout: 30_000,
  })
  expect(modelTransfers).toEqual([])
  const beforeKey = fetched.length
  await page.getByRole('button', { name: 'Connect an API key to collect more' }).click()
  await page.getByLabel('API key', { exact: true }).fill('valid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await page.getByRole('button', { name: 'Set up a larger collection' }).click()
  await expect(page.getByRole('button', { name: 'Collect comments', exact: true })).toBeVisible()
  await expect(page.getByLabel('Collection scope')).toHaveValue('document')
  expect(fetched).toHaveLength(beforeKey)
})

test('opt-in live Regulations.gov demo lookup and bounded collection', async ({ page }) => {
  test.skip(process.env.EXPLORER_LIVE !== '1', 'Set EXPLORER_LIVE=1 to use the official demo key.')
  test.setTimeout(90_000)
  await page.goto('./')
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  const ref = process.env.EXPLORER_LIVE_DOCUMENT ?? 'FDA-2009-N-0501-0012'
  await page.getByLabel('enter a docket ID').fill(ref)
  await page.getByRole('button', { name: 'Search →' }).click()
  await expect(page.getByRole('link', { name: 'Open official document' })).toBeVisible({ timeout: 45_000 })
  await page.locator('.load-options summary').click()
  await page.getByLabel('Collection scope').selectOption('document')
  await page.getByRole('button', { name: 'Preview a few comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText(/\d+ of \d+ loaded comments/),
  ).toBeVisible({ timeout: 40_000 })
})

test('a stalled or cancelled model leaves keyword browsing usable', async ({ page }) => {
  test.setTimeout(60_000)
  let unblock!: () => void
  const release = new Promise<void>((resolve) => {
    unblock = resolve
  })
  await page.route('**/models/minilm/config.json', async (route) => {
    await release
    await route.abort().catch(() => {})
  })
  try {
    await page.goto('./')
    await page.locator('input[type=file]').setInputFiles({
      name: 'cancel.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify([{ id: 'local-1', text: 'Glacial sediment monitoring.' }])),
    })
    await expect(page.getByText('Loading the local language model')).toBeVisible({ timeout: 30_000 })
    await page.getByRole('button', { name: 'Comments', exact: true }).click()
    await page.getByLabel('Search mode').selectOption('fts')
    await page.getByLabel('Search inline text').fill('sediment AND monitoring')
    await expect(page.getByText('local-1', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Stop analysis' }).click()
    unblock()
    await expect(page.getByRole('button', { name: 'Run Smart search and topics' })).toBeVisible({
      timeout: 30_000,
    })
    await expect(page.getByText('local-1', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Run Smart search and topics' }).click()
    await expect(page.getByRole('button', { name: 'Run Smart search and topics' })).toBeVisible({
      timeout: 30_000,
    })
    await expect(page.getByText('local-1', { exact: true })).toBeVisible()
  } finally {
    unblock()
  }
})

test('resume backfills records after a transient checkpoint write failure', async ({ page }) => {
  test.setTimeout(90_000)
  await api(page)
  await page.goto('./')
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.evaluate(() => {
    const put = IDBObjectStore.prototype.put
    let fail = true
    IDBObjectStore.prototype.put = function (value, key) {
      const request = put.call(this, value, key)
      if (fail && this.name === 'records') {
        fail = false
        this.transaction.abort()
      }
      return request
    }
  })
  await page.getByLabel('enter a docket ID').fill(documentId)
  await page.getByRole('button', { name: 'Search →' }).click()
  await page.locator('.load-options summary').click({ timeout: 30_000 })
  await page.getByLabel('Collection scope').selectOption('document')
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Preview a few comments' }).click()
  await expect(page.getByText(/Progress can be resumed in this tab/)).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Resume preview' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('2 of 2 loaded comments'),
  ).toBeVisible({ timeout: 30_000 })
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('2 of 2 loaded comments'),
  ).toBeVisible()
})

test('opt-in large import and export with the runtime unavailable', async ({ page }, info) => {
  test.skip(process.env.EXPLORER_TEST_LARGE !== '1', 'Set EXPLORER_TEST_LARGE=1 to run the export workload.')
  test.setTimeout(90_000)
  const count = 10_000
  const rows = Array.from({ length: count }, (_, i) => ({
    commentId: `SYN-EXPORT-${i}`,
    comment:
      `Synthetic public submission ${i}. ` + 'A longer inline comment for export validation. '.repeat(12),
  }))
  await page.route('**/runtime/**', (route) => route.abort())
  await page.goto('./')
  await mkdir(info.outputDir, { recursive: true })
  const filename = info.outputPath('synthetic-large.json')
  await writeFile(filename, JSON.stringify(rows))
  const started = performance.now()
  await page.locator('input[type=file]').setInputFiles(filename, { timeout: 25_000 })
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText(/10,?000 of 10,?000 loaded comments/),
  ).toBeVisible({ timeout: 25_000 })
  const imported = performance.now()
  await page.getByText('Export', { exact: true }).click()
  await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption('json')
  const pending = page.waitForEvent('download', { timeout: 25_000 })
  await page.getByRole('button', { name: /^Download .* comments?$/ }).click()
  const file = await pending
  const payload = await readFile((await file.path())!)
  const exported = performance.now()
  const recovered = JSON.parse(payload.toString('utf8')) as typeof rows
  expect(recovered).toHaveLength(count)
  expect(recovered.at(-1)).toMatchObject(rows[count - 1])
  console.log(
    `Synthetic JSON import: ${Math.round(imported - started)} ms. Export: ${Math.round(exported - imported)} ms, ${payload.length} bytes.`,
  )
})

test('selection URLs restore the explorer and browser history walks through changes', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: async (url: string) => sessionStorage.setItem('copied-selection', url) },
    })
  })
  await page.goto('./')
  await page.getByRole('button', { name: 'Open example' }).click()
  await page.getByRole('button', { name: /View 16 comments/ }).click()
  const group = page.getByRole('heading', { name: 'Representative comment' })
  await expect(group).toBeVisible()
  await page.getByRole('button', { name: 'View 16 matching comments' }).click()
  const comments = page.getByRole('heading', { name: 'Original comments' })
  const chip = page.getByRole('button', { name: /Remove group filter/ })
  await expect(comments).toBeVisible()
  await expect(chip).toBeVisible()
  await page.getByLabel('Sort').selectOption('newest')
  await expect(page).toHaveURL(/sort=newest/)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  await page.getByRole('button', { name: 'Copy link' }).click()
  await expect(page.getByText('Link copied.', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Close share' }).click()
  const shared = await page.evaluate(() => sessionStorage.getItem('copied-selection'))
  const portable = new URL(shared!)
  expect(portable.searchParams.get('format')).toBe('1')
  expect(portable.searchParams.has('analysis')).toBe(true)
  portable.searchParams.delete('format')
  portable.searchParams.delete('analysis')
  expect(portable.href).toBe(page.url())

  await page.goBack()
  await expect(page.getByLabel('Sort')).toHaveValue('relevance')
  await page.goBack()
  await expect(group).toBeVisible()
  await expect(chip).toHaveCount(0)
  await page.goForward()
  await expect(comments).toBeVisible()
  await expect(chip).toBeVisible()
  await page.goForward()
  await expect(page.getByLabel('Sort')).toHaveValue('newest')

  const recipient = await page.context().newPage()
  await recipient.goto(shared!)
  await expect(recipient.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(recipient.getByRole('button', { name: /Remove group filter/ })).toBeVisible()
  await expect(recipient.getByLabel('Sort')).toHaveValue('newest')
  await expect(recipient.getByRole('checkbox', { name: 'Group similar comments' })).not.toBeChecked()
})

test('an uncached docket link prompts for download without calling Regulations.gov', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('api.regulations.gov')) requests.push(request.url())
  })
  await page.goto('./?data=live&source=EPA-HQ-OAR-2024-0001&scope=docket&limit=4&view=comments')
  await expect(page.getByRole('button', { name: 'Preview a few comments' })).toBeEnabled()
  await expect(page.getByRole('button', { name: 'Connect API key to collect comments' })).toBeVisible()
  await expect(page.getByText(/Download comments for EPA-HQ-OAR-2024-0001/)).toBeVisible()
  await expect(page.getByLabel('Collection scope')).toHaveValue('docket')
  await expect(page.getByLabel('Comment limit')).toHaveValue('4')
  expect(requests).toEqual([])
})

test('a matching saved collection restores a shared selection without downloading comments', async ({
  page,
}) => {
  const requests: string[] = []
  await page.route('**/runtime/*/manifest.json', (route) => route.fulfill({ status: 503 }))
  page.on('request', (request) => {
    if (request.url().includes('api.regulations.gov')) requests.push(request.url())
  })
  await seedSavedCollection(page)
  await page.goto('./?data=live&source=EPA-HQ-OAR-2024-0001&scope=docket&limit=4&view=comments&q=water')
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page.getByLabel('Search inline text')).toHaveValue('water')
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  expect(requests).toEqual([])
})

test('local imports survive skip navigation and history traversal', async ({ page }) => {
  await page.route('**/runtime/*/manifest.json', (route) => route.fulfill({ status: 503 }))
  await seedSavedCollection(page)
  await page.locator('input[type=file]').setInputFiles({
    name: 'local-history.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify([{ id: 'LOCAL-1', text: 'Water monitoring' }])),
  })
  const title = page.getByRole('heading', { name: 'local-history.json' })
  await expect(title).toBeVisible()
  await page.getByRole('link', { name: 'Skip to content' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('main')).toBeFocused()
  await expect(title).toBeVisible()
  await page.evaluate(() => {
    location.hash = 'main'
  })
  await expect(page).toHaveURL(/#main$/)
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page.goBack()
  await expect(title).toBeVisible()
  await page.goForward()
  await page.getByRole('button', { name: 'Public Comment Explorer' }).click()
  await page.goBack()
  await expect(title).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await page.reload()
  await expect(page.getByText('Reopen your local file to restore this selection.')).toBeVisible()
  await expect(page.locator('.dataset-head')).toHaveCount(0)
  await page.getByRole('button', { name: 'Public Comment Explorer' }).click()
  expect(await page.evaluate(() => history.state)).toBeNull()
})

test('shared timeline links preserve chart settings and warn about different records', async ({ page }) => {
  await page.goto('./?data=example&version=other')
  await expect(page.getByText(/differs from the shared version/)).toBeVisible()
  await page.getByText('Chart options').click()
  await page.getByLabel('Date field', { exact: true }).selectOption('received')
  await page.getByLabel('Bar width').selectOption('7')
  await page.getByLabel('Scale').selectOption({ label: 'Share' })
  await expect(page).toHaveURL(/scale=share/)
  await page.goBack()
  await expect(page.getByLabel('Scale')).toHaveValue('false')
  await page.goForward()
  await page.reload()
  await page.getByText('Chart options').click()
  await expect(page.getByLabel('Date field', { exact: true })).toHaveValue('received')
  await expect(page.getByLabel('Bar width')).toHaveValue('7')
  await expect(page.getByLabel('Scale')).toHaveValue('true')
})

test('a shared FTS search waits for keyword expression search to be available', async ({ page }) => {
  await page.route('**/example.json', (route) => route.fulfill({ path: 'tests/fixtures/snapshot.json' }))
  await page.goto('./?data=snapshot&view=comments&mode=fts&q=water+OR+utilities')
  await expect(page.getByLabel('Search mode')).toHaveValue('fts')
  await expect(page.getByText(/Enable the selected search mode/)).toBeVisible()
  await expect(page.getByText('No comments match this search and selection.')).toHaveCount(0)
  await page.getByLabel('Search mode').selectOption('exact')
  await expect(page.getByText('No comments match this search and selection.')).toBeVisible()
})

async function seedSavedCollection(page: Page, startedAt?: string) {
  await page.goto('./')
  await expect
    .poll(() =>
      page.evaluate(async () =>
        (await indexedDB.databases()).some(({ name }) => name === 'public-comment-explorer'),
      ),
    )
    .toBe(true)
  await page.evaluate(async (startedAt) => {
    const database = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open('public-comment-explorer', 2)
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
    })
    const id = 'shared-test'
    const docket = 'EPA-HQ-OAR-2024-0001'
    await new Promise<void>((resolve, reject) => {
      const tx = database.transaction(['checkpoint', 'records'], 'readwrite')
      tx.objectStore('checkpoint').put(
        {
          request: {
            id,
            source: {
              id: docket,
              docket,
              kind: 'docket',
              title: 'Saved test docket',
              url: `https://www.regulations.gov/docket/${docket}`,
            },
            scope: 'docket',
            limit: 4,
            since: '',
            persist: true,
            startedAt,
          },
          complete: true,
        },
        'active',
      )
      tx.objectStore('records').put(
        { commentId: 'SAVED-001', comment: 'A saved comment about water monitoring' },
        [id, 'SAVED-001'],
      )
      tx.oncomplete = () => resolve()
      tx.onabort = () => reject(tx.error)
    })
    database.close()
  }, startedAt)
}

test('saved collection freshness and refresh preserve data until a replacement succeeds', async ({
  page,
}) => {
  test.setTimeout(180_000)
  await page.route('**/models/minilm/**', (route) => route.abort())
  await seedSavedCollection(page, '2024-01-01T00:00:00Z')
  test.skip(!(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)))
  let unavailable = true
  let checks = 0
  const document = 'EPA-HQ-OAR-2024-0001-0001'
  const firstComment = 'EPA-HQ-OAR-2024-0001-0004'
  const secondComment = 'EPA-HQ-OAR-2024-0001-0003'
  await page.route('https://api.regulations.gov/v4/**', async (route) => {
    const url = new URL(route.request().url())
    const headers = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'X-Api-Key',
      'Access-Control-Allow-Methods': 'GET, OPTIONS',
    }
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
    const listing = (data: object[]) => ({
      data,
      meta: {
        totalElements: data.length,
        pageNumber: 1,
        totalPages: 1,
        lastPage: true,
        firstPage: true,
        pageSize: 250,
        numberOfElements: data.length,
      },
    })
    const documentResource = {
      type: 'documents',
      id: document,
      attributes: { objectId: 'doc-internal-1' },
    }
    if (url.pathname === '/v4/documents') return route.fulfill({ headers, json: listing([documentResource]) })
    if (url.pathname.startsWith('/v4/documents/'))
      return route.fulfill({ headers, json: { data: documentResource } })
    if (url.pathname === '/v4/comments') {
      if (url.searchParams.get('sort') === '-lastModifiedDate') checks++
      return route.fulfill({
        headers,
        json: listing([
          { type: 'comments', id: firstComment, attributes: { lastModifiedDate: '2025-01-01T00:00:00Z' } },
          { type: 'comments', id: secondComment, attributes: { lastModifiedDate: '2025-01-01T00:00:00Z' } },
        ]),
      })
    }
    if (unavailable) return route.fulfill({ headers, status: 429, json: {} })
    return route.fulfill({
      headers,
      json: {
        data: {
          type: 'comments',
          id: url.pathname.endsWith(firstComment) ? firstComment : secondComment,
          attributes: {
            postedDate: '2025-01-01T00:00:00Z',
            comment: url.pathname.endsWith(firstComment)
              ? 'Refreshed water monitoring comment'
              : 'Restored water quality record',
          },
        },
      },
    })
  })
  const link = './?data=live&source=EPA-HQ-OAR-2024-0001&scope=docket&limit=4&view=comments&q=water'
  await page.goto(link)
  await expect(page.getByText('Updates available', { exact: true })).toBeVisible({ timeout: 55_000 })
  await page.reload()
  await expect(page.getByText('Updates available', { exact: true })).toBeVisible()
  expect(checks).toBe(1)
  const refresh = page.getByRole('button', { name: 'Refresh data' })
  await refresh.click()
  await expect(page.getByLabel('API key', { exact: true })).toBeFocused()
  await page.getByLabel('API key', { exact: true }).fill('valid_key_for_fixture')
  await page.getByRole('button', { name: 'Validate key' }).click()
  await expect(page.getByText(/Refresh failed/)).toBeVisible({ timeout: 55_000 })
  await expect(page.getByText('A saved comment about water monitoring')).toBeVisible()
  unavailable = false
  await refresh.click()
  await expect(page.getByText('Comments refreshed.')).toBeVisible({ timeout: 55_000 })
  await expect(page.getByText('Refreshed water monitoring comment')).toBeVisible()
  const cards = page.locator('article strong')
  await expect(cards).toHaveText([firstComment, secondComment])
  await page.reload()
  await expect(page.getByText('Refreshed water monitoring comment')).toBeVisible()
  await expect(page.getByLabel('Search inline text')).toHaveValue('water')
  await expect(cards).toHaveText([firstComment, secondComment])
  await expect(page.getByText(/differs from the shared version/)).toHaveCount(0)
})

test('a topic map rectangle opens every represented comment and can be cleared', async ({ page }) => {
  await page.goto('./?data=example&view=topics')
  await page.getByText('Map tools', { exact: true }).click()
  await page.getByLabel('Pointer mode').selectOption('area')
  const canvas = page.locator('canvas')
  await canvas.evaluate((element) => element.scrollIntoView({ block: 'center' }))
  const drag = async (from: [number, number], to: [number, number]) => {
    const size = (await canvas.boundingBox())!
    const position = ([x, y]: [number, number]) => ({
      x: size.width / 2 + (x - 0.5) * (size.width - 44),
      y: size.height / 2 + (y - 0.5) * (size.height - 36),
    })
    await canvas.hover({ position: position(from) })
    const box = (await canvas.boundingBox())!
    const end = position(to)
    await page.mouse.down()
    await page.mouse.move(box.x + end.x, box.y + end.y, { steps: 5 })
    await page.mouse.up()
  }
  await drag([0.03, 0.03], [0.1, 0.1])
  const open = page.getByRole('button', { name: 'View selected comments' })
  await expect(open).toBeDisabled()
  await expect(page.getByText('No points in this area.')).toBeVisible()
  await drag([0.12, 0.18], [0.35, 0.48])
  await expect(page.getByRole('button', { name: 'Clear area selection (3)' })).toBeVisible()
  await open.click()
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeFocused()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('18 of 40 loaded comments'),
  ).toBeVisible()
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('18 of 40 loaded comments'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Remove area filter: Topic map area' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('40 of 40 loaded comments'),
  ).toBeVisible()
})

test('portable links omit unrelated URL parameters and reject changed analysis selections', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./?data=example&view=comments&group=sample-group-1&api_key=private-fixture-parameter')
  const share = page.getByRole('button', { name: 'Share', exact: true })
  await share.click()
  const dialog = page.getByRole('dialog', { name: 'Share this view' })
  const link = new URL(await dialog.getByLabel('Selection link').inputValue())
  expect(link.searchParams.get('format')).toBe('1')
  expect(link.searchParams.get('view')).toBe('comments')
  expect(link.searchParams.has('api_key')).toBe(false)
  expect(link.searchParams.has('analysis')).toBe(true)
  await page.keyboard.press('Escape')
  await expect(share).toBeFocused()
  link.searchParams.set('analysis', 'changed')
  await page.goto(link.href)
  await expect(page.getByText(/analysis differs from the shared version/)).toBeVisible()
  await expect(page.getByRole('button', { name: /Remove group filter/ })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
})

test('portrait findings open the exact supporting records', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 })
  await page.goto('./')
  await page.getByRole('button', { name: 'View 5 comments posted on Apr 6' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('5 of 40 loaded comments'),
  ).toBeVisible()
  await page.goto('./?data=example&view=comments&q=libraries&mode=exact')
  await page.getByRole('button', { name: 'Overview', exact: true }).click()
  await expect(page.getByRole('heading', { name: /30 of 37 comments/ })).toBeFocused()
  await page.getByRole('button', { name: /Read 16 comments in the largest group/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('16 of 40 loaded comments'),
  ).toBeVisible()
  await expect(page.getByLabel('Search inline text')).toHaveValue('')
  await page.goBack()
  await expect(page.getByRole('button', { name: 'Overview', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(page.getByRole('heading', { name: /30 of 37 comments/ })).toBeInViewport()
  for (const name of ['Overview', 'Timeline', 'Wording', 'Topics', 'Comments']) {
    await expect(page.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: 1 })
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('portrait export distinguishes search, filters, and loaded comments', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./?data=example&view=comments&q=libraries&mode=exact')
  await expect(page.getByText('9 matching comments', { exact: false }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Export', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Export comments' })
  await expect(dialog.getByRole('radio', { name: /9 search matches/ })).toBeChecked()
  await dialog.getByRole('combobox', { name: 'Format', exact: true }).selectOption('json')
  const pending = page.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Download 9 comments' }).click()
  const file = await pending
  expect(JSON.parse(await readFile((await file.path())!, 'utf8'))).toHaveLength(9)
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  const group = page.getByRole('combobox', { name: 'Repeated-text group' })
  await expect(group).toBeVisible()
  expect((await group.boundingBox())!.x + (await group.boundingBox())!.width).toBeLessThan(390)
  await group.selectOption('sample-group-1')
  await page.getByRole('button', { name: 'View search results' }).click()
  await page.getByRole('button', { name: 'Export', exact: true }).click()
  await expect(dialog.getByRole('radio', { name: /16 comments matching filters/ })).toBeVisible()
  await dialog.getByRole('radio', { name: '40 loaded comments' }).check()
  const pendingAll = page.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Download 40 comments' }).click()
  const all = await pendingAll
  expect(all.suggestedFilename()).toBe('public-comments-all.json')
  expect(JSON.parse(await readFile((await all.path())!, 'utf8'))).toHaveLength(40)
})

test('portrait topics put the counting basis before the map', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./?data=example&view=topics')
  const list = page.getByRole('heading', { name: 'Topics in this selection' })
  const map = page.getByRole('heading', { name: 'Text similarity' })
  expect((await list.boundingBox())!.y).toBeLessThan((await map.boundingBox())!.y)
  await expect(page.getByText(/Ranked by share of 10 distinct messages/)).toBeVisible()
  await page.getByRole('button', { name: 'Comments with text', exact: true }).click()
  await expect(page.getByText(/Ranked by share of 37 comments/)).toBeVisible()
  await expect(
    page.getByRole('button', { name: /rate increases.*18 comments.*3 distinct messages.*48.6%/ }),
  ).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test.describe('portrait touch input', () => {
  test.use({ viewport: { width: 360, height: 756 }, isMobile: true, hasTouch: true })

  test('a bar tap brings its evidence and clear action into view', async ({ page, browserName }) => {
    test.skip(browserName === 'firefox', 'Firefox does not support mobile viewport emulation.')
    await page.goto('./?data=example&view=timeline')
    const bar = page.getByRole('button', { name: /^Apr 6, 2025: 5 total/ })
    await bar.tap()
    await expect(bar).toHaveAttribute('aria-pressed', 'true')
    const selection = page.getByRole('group', { name: 'Selected date' })
    await expect(selection.getByRole('button', { name: 'View 5 comments', exact: true })).toBeInViewport()
    await selection.getByRole('button', { name: 'Clear date', exact: true }).tap()
    await expect(bar).toHaveAttribute('aria-pressed', 'false')
  })
})

test('mobile analysis toolbar compacts on scroll down and expands on scroll up', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./?data=example&view=comments')
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  const toolbar = page.getByRole('navigation', { name: 'Analysis views' })
  const height = () => toolbar.evaluate((element) => element.getBoundingClientRect().height)
  const fullHeight = await height()

  await page.evaluate(() => window.scrollTo(0, 400))
  await expect.poll(height).toBeLessThan(fullHeight)
  await expect(toolbar.getByRole('button')).toHaveCount(5)
  await expect
    .poll(() =>
      toolbar
        .getByRole('button', { name: 'Topics' })
        .evaluate((element) => element.getBoundingClientRect().height),
    )
    .toBeGreaterThanOrEqual(44)

  await page.evaluate(() => window.scrollTo(0, 360))
  await expect.poll(height).toBe(fullHeight)
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(72)
})
