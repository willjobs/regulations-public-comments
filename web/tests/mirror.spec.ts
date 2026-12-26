import { expect, test } from '@playwright/test'
import type { BrowserContext, Page } from '@playwright/test'

const docket = 'EPA-HQ-2025-0009'
const count = 40
const id = (n: number) => `${docket}-${String(n).padStart(4, '0')}`

async function mirror(context: BrowserContext, { delay = 0 } = {}) {
  const state = { delay, reads: [] as string[], api: [] as string[] }
  context.on('request', (request) => {
    if (request.url().includes('api.regulations.gov')) state.api.push(request.url())
  })
  const files = new Map<string, object>([
    [
      `raw-data/EPA/${docket}/text-${docket}/docket/${docket}.json`,
      { data: { id: docket, type: 'dockets', attributes: { title: 'Fictional archive docket' } } },
    ],
  ])
  for (let n = 1; n <= count; n++)
    files.set(`raw-data/EPA/${docket}/text-${docket}/comments/${id(n)}.json`, {
      data: {
        id: id(n),
        type: 'comments',
        attributes: {
          docketId: docket,
          title: `Fictional comment ${n}`,
          comment: `Please monitor water quality at fictional site ${n}.`,
          postedDate: '2025-03-03T05:00:00Z',
          withdrawn: n === count,
        },
      },
    })
  await context.route('https://mirrulations.s3.amazonaws.com/**', async (route) => {
    const headers = { 'Access-Control-Allow-Origin': '*' }
    expect(route.request().headers()['x-api-key']).toBeUndefined()
    const url = new URL(route.request().url())
    if (url.searchParams.get('list-type') === '2') {
      const prefix = url.searchParams.get('prefix')!
      const contents = [...files.keys()]
        .filter((key) => key.startsWith(prefix))
        .map(
          (key) =>
            `<Contents><Key>${key}</Key><LastModified>2025-03-06T00:00:00.000Z</LastModified><ETag>"${key}"</ETag><Size>100</Size></Contents>`,
        )
        .join('')
      return route.fulfill({
        headers,
        contentType: 'application/xml',
        body: `<ListBucketResult><IsTruncated>false</IsTruncated>${contents}</ListBucketResult>`,
      })
    }
    const key = decodeURIComponent(url.pathname.slice(1))
    const file = files.get(key)
    if (key.includes('/comments/')) {
      state.reads.push(key)
      if (state.delay) await new Promise((resolve) => setTimeout(resolve, state.delay))
    }
    await route.fulfill(file ? { headers, json: file } : { headers, status: 404, body: '' }).catch(() => {})
  })
  return state
}

async function open(page: Page, reference = docket) {
  // Loading from the archive must not depend on Promise Integration, as in Firefox and WebKit.
  await page.addInitScript(() => {
    Reflect.deleteProperty(WebAssembly, 'Suspending')
    Reflect.deleteProperty(WebAssembly, 'promising')
  })
  await page.goto('./')
  await page.getByLabel('Docket ID, document ID').fill(reference)
  await page.getByRole('button', { name: 'Search →' }).click()
}

async function overflows(page: Page) {
  return page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
}

test('a visitor without a key loads comments from the archive, shares and refreshes them', async ({
  page,
  context,
}) => {
  const state = await mirror(context)
  // No Python runtime is needed to find or load comments.
  await context.route('**/runtime/**', (route) => route.abort())
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page)
  await expect(page.getByRole('heading', { name: 'Fictional archive docket' })).toBeVisible()
  await expect(page.getByText(/has 40 comments in this docket, last updated 2025-03-06/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Preview a few comments' })).toHaveCount(0)
  await expect(page.getByLabel('Record limit')).toHaveValue('500')
  expect(await overflows(page)).toBe(false)
  await page.getByLabel('Record limit').fill('10')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(page.getByText('10 of 10 sampled records')).toBeVisible()
  await expect(page.getByText(/This partial load is a random sample/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Fictional archive docket' })).toBeVisible()
  expect(await overflows(page)).toBe(false)
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.getByText(/fictional site/).first()).toBeVisible()

  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const link = await page
    .getByRole('dialog', { name: 'Share this view' })
    .getByLabel('Selection link')
    .inputValue()
  expect(new URL(link).searchParams.get('via')).toBe('mirror')
  await page.keyboard.press('Escape')

  const reads = state.reads.length
  await page.getByRole('button', { name: 'Refresh data' }).click()
  await expect(page.getByText('Comments refreshed.')).toBeVisible()
  expect(state.reads.length).toBeGreaterThan(reads)

  const recipient = await context.newPage()
  await recipient.goto(link)
  await expect(recipient.getByText(`Download comments for ${docket}`)).toBeVisible()
  await expect(recipient.getByLabel('Record limit')).toHaveValue('10')
  await recipient.getByRole('button', { name: 'Load comments' }).click()
  await expect(recipient.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(recipient.getByText('10 of 10 sampled records')).toBeVisible()
  await expect(recipient.getByText(/differs from the shared version/)).toHaveCount(0)
  expect(state.api).toEqual([])
})

test('archive loading pauses, survives a reload and resumes without reading records again', async ({
  page,
  context,
}) => {
  const state = await mirror(context, { delay: 2000 })
  await open(page)
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Load comments' }).click()
  const progress = page.getByRole('region', { name: 'Collection progress' })
  await expect(progress).toContainText('comments in the archive')
  await progress.getByRole('button', { name: 'Pause collection' }).click()
  await expect(progress).toContainText('Collection paused')
  await page.reload()
  await expect(progress).toContainText('Collection paused')
  state.delay = 0
  const reads = state.reads.length
  await progress.getByRole('button', { name: 'Resume collection' }).click()
  // The one withdrawn comment is left out.
  await expect(page.getByText('39 of 39 loaded records')).toBeVisible()
  await expect(page.getByText('Withdrawn comments left out: 1.')).toBeVisible()
  expect(state.reads.length - reads).toBeLessThan(count)
  await page.reload()
  await expect(page.getByText('39 of 39 loaded records')).toBeVisible()
  expect(state.api).toEqual([])
})

test('a docket missing from the archive offers the official API', async ({ page, context }) => {
  await mirror(context)
  await context.route('https://api.regulations.gov/**', (route) => {
    const headers = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'X-Api-Key',
    }
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
    return route.fulfill({ headers, json: { data: { attributes: { title: 'Only on the API' } } } })
  })
  await page.goto('./')
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.getByLabel('Docket ID, document ID').fill('EPA-HQ-2025-0010')
  await page.getByRole('button', { name: 'Search →' }).click()
  await expect(page.getByRole('heading', { name: 'Only on the API' })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText(/archive has no comments for this regulation/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load comments' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Preview a few comments' })).toBeVisible()
})

test('a visitor with a key gets the same archive lookup, with the official API as the other choice', async ({
  page,
  context,
}) => {
  const state = await mirror(context)
  await page.addInitScript(() =>
    localStorage.setItem('public-comment-explorer.api-key.v1', 'valid_key_for_fixture'),
  )
  await open(page)
  await expect(page.getByRole('button', { name: 'Collect from Regulations.gov' })).toBeVisible()
  await page.getByLabel('Record limit').fill('5')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(page.getByText('5 of 5 sampled records')).toBeVisible()
  expect(state.api).toEqual([])
})
