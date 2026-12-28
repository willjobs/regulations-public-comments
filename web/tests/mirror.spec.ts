import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { archive, comment, digest, docket, documentA, id, officialApi } from './fixtures/archive'

async function open(page: Page, reference = docket, { promiseIntegration = false } = {}) {
  // Loading from the archive must not depend on Promise Integration, as in Firefox and WebKit.
  if (!promiseIntegration)
    await page.addInitScript(() => {
      Reflect.deleteProperty(WebAssembly, 'Suspending')
      Reflect.deleteProperty(WebAssembly, 'promising')
    })
  await page.goto('./')
  await page.getByLabel('enter a docket ID').fill(reference)
  await page.getByRole('button', { name: 'Search →' }).click()
}

const overflows = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)

const addKey = (page: Page) =>
  page.addInitScript(() =>
    localStorage.setItem('public-comment-explorer.api-key.v1', 'valid_key_for_fixture'),
  )

async function shareLink(page: Page) {
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const link = await page
    .getByRole('dialog', { name: 'Share this view' })
    .getByLabel('Selection link')
    .inputValue()
  await page.keyboard.press('Escape')
  return link
}

test('a visitor without a key loads comments from the archive, shares and refreshes them', async ({
  page,
  context,
}) => {
  const state = await archive(context)
  // No Python runtime is needed to find or load comments.
  await context.route('**/runtime/**', (route) => route.abort())
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page)
  await expect(page.getByRole('heading', { name: 'Fictional archive docket' })).toBeVisible()
  await expect(page.getByText('40 comments in this docket (archive last updated Mar 6, 2025)')).toBeVisible()
  await expect(page.getByText(/All of them will load/)).toBeVisible()
  await expect(page.getByRole('button', { name: /Load all/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Preview a few comments' })).toHaveCount(0)
  await expect(page.getByLabel('Comment limit')).toHaveValue('500')
  expect(await overflows(page)).toBe(false)
  // The closed options say what will load, and come before the load action in keyboard order.
  const options = page.locator('.load-options summary')
  await expect(options).toHaveText('Options · Whole docket, up to 500 comments')
  await expect(page.getByLabel('Comment limit')).toBeHidden()
  await options.focus()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Load comments' })).toBeFocused()
  await options.click()
  await page.getByLabel('Comment limit').fill('10')
  await expect(page.getByText('random sample of up to 10')).toBeVisible()
  await expect(page.getByRole('button', { name: /Load all comments \(about 1 second\)/ })).toBeVisible()
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('10 of 10 sampled comments'),
  ).toBeVisible()
  await expect(page.getByText('This partial load is a random sample')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Fictional archive docket' })).toBeVisible()
  expect(await overflows(page)).toBe(false)
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.getByText(/fictional site/).first()).toBeVisible()

  const link = await shareLink(page)
  expect(new URL(link).searchParams.get('via')).toBe('mirror')

  const reads = state.reads.length
  await page.getByRole('button', { name: 'Refresh data' }).click()
  await expect(page.getByText('Comments refreshed.')).toBeVisible()
  expect(state.reads.length).toBeGreaterThan(reads)

  const recipient = await context.newPage()
  await recipient.goto(link)
  await expect(recipient.getByText(`Download comments for ${docket}`)).toBeVisible()
  // A link that sets a limit opens the options.
  await expect(recipient.getByLabel('Comment limit')).toBeVisible()
  await expect(recipient.getByLabel('Comment limit')).toHaveValue('10')
  await recipient.getByRole('button', { name: 'Load comments' }).click()
  await expect(recipient.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(
    recipient.getByLabel('Active filters', { exact: true }).getByText('10 of 10 sampled comments'),
  ).toBeVisible()
  await expect(recipient.getByText(/differs from the shared version/)).toHaveCount(0)
  expect(state.api).toEqual([])
})

test('archive loading pauses, survives a reload and resumes, picking up a new comment', async ({
  page,
  context,
}) => {
  const state = await archive(context)
  state.holdAfter(12)
  await open(page)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Load comments' }).click()
  const progress = page.getByRole('region', { name: 'Collection progress' })
  await expect.poll(() => state.held).toBeGreaterThan(0)
  await progress.getByRole('button', { name: 'Pause collection' }).click()
  await expect(progress).toContainText('Collection paused')
  state.release()
  await page.reload()
  await expect(progress).toContainText('Collection paused')
  // This comment sorts before the first one in sample order, so it is behind the saved position.
  const first = Array.from({ length: 40 }, (_, n) => digest(id(n + 1))).sort()[0]
  let added = 1000
  while (digest(id(added)) >= first) added++
  state.add(added)
  const reads = state.reads.length
  await progress.getByRole('button', { name: 'Resume collection' }).click()
  // The one withdrawn comment is left out.
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('40 of 40 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText('Withdrawn comments left out: 1.')).toBeVisible()
  await expect(page.getByText('Partial collection')).toHaveCount(0)
  expect(state.reads.length - reads).toBeLessThan(41)
  expect(state.reads.slice(reads).some((key) => key.includes(id(added)))).toBe(true)
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('40 of 40 loaded comments'),
  ).toBeVisible()
  expect(state.api).toEqual([])
})

test('a docket loaded from a document keeps its title and holds the headline until loaded', async ({
  page,
  context,
}) => {
  const state = await archive(context)
  await context.route('**/runtime/**', (route) => route.abort())
  state.holdAfter(12)
  await open(page, documentA)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Keep collection progress').check()
  // Comments are first shown a second after the page opens.
  await page.waitForFunction(() => performance.now() > 1000)
  await page.getByRole('button', { name: 'Load comments' }).click()
  const title = page.getByRole('heading', { level: 1, name: 'Fictional rule obj-a' })
  const headline = page.locator('#overview-heading')
  await expect.poll(() => state.held).toBeGreaterThan(0)
  await expect(headline).toHaveText('Loading comments')
  await expect(page.getByRole('heading', { name: 'Other findings' })).toHaveCount(0)
  await expect(title).toBeVisible()
  state.release()
  await expect(headline).not.toHaveText('Loading comments')
  await expect(title).toBeVisible()
  await page.reload()
  await expect(title).toBeVisible()
})

test('a document load samples that document, then loads all of it', async ({ page, context }) => {
  const state = await archive(context)
  await open(page, documentA)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Collection scope').selectOption('document')
  await expect(page.getByText("random sample of this document's comments")).toBeVisible()
  await page.getByLabel('Comment limit').fill('10')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('10 of 10 sampled comments'),
  ).toBeVisible()
  await expect(
    page.getByText("This partial load is a random sample of this document's comments"),
  ).toBeVisible()
  await page.getByRole('button', { name: /^Load all \(/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('30 of 30 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText('Partial collection')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Load all/ })).toHaveCount(0)
  expect(state.api).toEqual([])
})

test('loading more continues the sample and the share link reproduces it', async ({ page, context }) => {
  const state = await archive(context, { count: 520 })
  await open(page)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Comment limit').fill('10')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('10 of 10 sampled comments'),
  ).toBeVisible()
  const reads = state.reads.length
  await page.getByRole('button', { name: 'Load 500 more' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('510 of 510 sampled comments'),
  ).toBeVisible()
  // The first ten are not requested again, apart from reads that were still in flight.
  expect(state.reads.length - reads).toBeLessThanOrEqual(510)
  const link = await shareLink(page)
  expect(new URL(link).searchParams.get('limit')).toBe('510')

  const recipient = await context.newPage()
  await recipient.goto(link)
  await recipient.getByRole('button', { name: 'Load comments' }).click()
  await recipient.getByRole('button', { name: 'Confirm load' }).click()
  await expect(
    recipient.getByLabel('Active filters', { exact: true }).getByText('510 of 510 sampled comments'),
  ).toBeVisible()
  await expect(recipient.getByText(/differs from the shared version/)).toHaveCount(0)

  await page.getByRole('button', { name: /^Load all \(/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('519 of 519 loaded comments'),
  ).toBeVisible()
  expect(state.api).toEqual([])
})

test('Load all in the lookup takes the whole docket', async ({ page, context }) => {
  await archive(context)
  await open(page)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Comment limit').fill('5')
  await page.getByRole('button', { name: /Load all comments/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
})

test('a saved collection learns of archive changes without a key', async ({ page, context }) => {
  const state = await archive(context)
  await open(page)
  await page.locator('.load-options summary').click()
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  const reopen = async (days: number) => {
    await page.clock.setFixedTime(Date.now() + days * 86_400_000)
    await page.reload()
    await expect(
      page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
    ).toBeVisible()
  }
  await reopen(2)
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem('public-comment-explorer.freshness.v1')))
    .toContain('"available":false')
  await expect(page.getByText('Updates available')).toHaveCount(0)
  state.add(41)
  await reopen(4)
  await expect(page.getByText('Updates available')).toBeVisible()
  await page.getByRole('button', { name: 'Refresh data' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('40 of 40 loaded comments'),
  ).toBeVisible()
  expect(state.api).toEqual([])
})

test('a check against Regulations.gov fetches only differences and is safe to retry', async ({
  page,
  context,
}) => {
  test.setTimeout(90_000)
  // The archive failed to fetch comment 41, which the API has, and comment 60, which it lacks.
  await archive(context, { unavailable: [41, 60] })
  // Comment 2 was edited, comment 3 is gone, 40 is withdrawn and 41 to 47 are new.
  const official = Array.from({ length: 47 }, (_, n) => comment(n + 1)).filter((entry) => entry.id !== id(3))
  official.find((entry) => entry.id === id(2))!.attributes.comment = 'An edited fictional comment.'
  official.find((entry) => entry.id === id(40))!.attributes.withdrawn = true
  const api = await officialApi(context, official, { modified: { [id(2)]: '2025-04-01T00:00:00Z' } })
  api.failDetailAt = 3
  await addKey(page)
  await open(page, docket, { promiseIntegration: true })
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.locator('.load-options summary').click()
  await page.getByLabel('Keep collection progress').check()
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  expect(api.requests).toBe(0)
  await expect(page.getByText('Comments that could not be read: 2.')).toBeVisible()

  await page.getByRole('button', { name: 'Check against Regulations.gov' }).click()
  const fetch = page.getByRole('button', { name: 'Fetch 8 comments' })
  await expect(fetch).toBeFocused({ timeout: 45_000 })
  await expect(page.getByText(/takes 8 API requests/)).toBeVisible()
  await fetch.click()
  await expect(page.getByRole('alert').filter({ hasText: 'Check failed' })).toContainText(
    /rate limit.*Your collection is unchanged/,
  )
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText(/Checked against Regulations.gov on/)).toHaveCount(0)

  await page.getByRole('button', { name: 'Retry check' }).click()
  // The two comments already fetched are not requested again.
  await page.getByRole('button', { name: 'Fetch 6 comments' }).click()
  const result = page.getByText(/Checked against Regulations.gov on [A-Z][a-z]{2} \d{1,2}, \d{4}:/)
  await expect(result).toContainText(
    '7 comments added, 1 updated; 1 no longer listed by Regulations.gov and removed',
  )
  await expect(page.getByText('Comments that could not be read: 1.')).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('45 of 45 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText(/differs from the shared version/)).toHaveCount(0)
  expect(api.details).toHaveLength(8)
  expect(new Set(api.details).size).toBe(8)
  expect(await overflows(page)).toBe(false)
  await expect(page.getByText('Refreshing drops the results of the check.')).toBeVisible()
  // The message goes away by itself, and the result stays under About this dataset.
  await expect(result).toBeHidden({ timeout: 20_000 })
  await page.getByText('About this dataset', { exact: true }).click()
  await expect(result).toBeVisible()
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('45 of 45 loaded comments'),
  ).toBeVisible()
  await expect(result).toBeHidden()
  await page.getByText('About this dataset', { exact: true }).click()
  await expect(result).toContainText('7 comments added, 1 updated')
  await expect(result).toBeVisible()
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await page
    .getByRole('searchbox', { name: /Search/ })
    .first()
    .fill('edited fictional')
  await expect(page.getByText('An edited fictional comment.').first()).toBeVisible()
})

test('stopping a check leaves the collection alone', async ({ page, context }) => {
  await archive(context)
  await officialApi(
    context,
    Array.from({ length: 50 }, (_, n) => comment(n + 1)),
  )
  await addKey(page)
  await open(page, docket, { promiseIntegration: true })
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.getByRole('button', { name: 'Load comments' }).click()
  await page.getByRole('button', { name: 'Check against Regulations.gov' }).click()
  await expect(page.getByRole('button', { name: /^Fetch \d+ comments$/ })).toBeVisible({ timeout: 45_000 })
  await expect(page.getByRole('button', { name: 'Refresh data' })).toBeDisabled()
  await page.getByRole('button', { name: 'Stop check' }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Check stopped' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry check' })).toBeFocused()
  await expect(page.getByRole('button', { name: 'Refresh data' })).toBeEnabled()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
})

test('a docket missing from the archive offers the official API', async ({ page, context }) => {
  await archive(context)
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
  await page.getByLabel('enter a docket ID').fill('EPA-HQ-2025-0010')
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
  const state = await archive(context)
  await addKey(page)
  await open(page)
  await expect(page.getByRole('radio', { name: /Mirrulations archive/ })).toBeChecked()
  await expect(page.getByRole('radio', { name: /Regulations.gov/ })).toBeVisible()
  await page.locator('.load-options summary').click()
  await page.getByLabel('Comment limit').fill('5')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('5 of 5 sampled comments'),
  ).toBeVisible()
  expect(state.api).toEqual([])
})

test('choosing Regulations.gov asks for a key, confirms it and loads from the API', async ({
  page,
  context,
}) => {
  test.setTimeout(90_000)
  await archive(context)
  const api = await officialApi(context, comments(1, 5))
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, docket, { promiseIntegration: true })
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.getByRole('radio', { name: /Regulations.gov/ }).check()
  await expect(page.getByText(/Each comment takes one request/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load comments' })).toHaveCount(0)
  expect(await overflows(page)).toBe(false)
  await page.getByRole('button', { name: 'Connect API key', exact: true }).click()

  const key = page.getByLabel('API key', { exact: true })
  await expect(key).toBeFocused()
  await key.fill('valid_key_for_fixture')
  await expect(key).toHaveAttribute('type', 'password')
  await page.getByRole('button', { name: 'Show key' }).click()
  await expect(key).toHaveAttribute('type', 'text')
  await page.getByRole('button', { name: 'Validate key' }).click()
  const accepted = page.getByText(/Your key works and is connected/)
  await expect(accepted).toBeVisible({ timeout: 45_000 })
  await expect(accepted).toBeFocused()
  // The key stays in the box, hidden again, and there is nothing left to validate.
  await expect(key).toHaveValue('valid_key_for_fixture')
  await expect(key).toHaveAttribute('type', 'password')
  await expect(page.getByRole('button', { name: 'Validate key' })).toHaveCount(0)
  expect(await overflows(page)).toBe(false)
  // The message goes away by itself without losing keyboard focus.
  const connection = page.getByRole('region', { name: 'API connection' })
  const close = connection.getByRole('button', { name: 'Close' })
  await expect(accepted).toHaveCount(0, { timeout: 20_000 })
  await expect(close).toBeFocused()
  const stored = () => page.evaluate(() => localStorage.getItem('public-comment-explorer.api-key.v1'))
  expect(await stored()).toBeNull()
  await page.getByLabel('Remember API key').check()
  expect(await stored()).toBe('valid_key_for_fixture')
  await page.getByLabel('Remember API key').uncheck()
  expect(await stored()).toBeNull()
  await key.fill('another_key_for_fixture')
  await expect(page.getByText(/current key stays connected/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Validate key' })).toBeVisible()
  await key.fill('valid_key_for_fixture')
  await close.click()
  await expect(connection).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Menu', exact: true })).toBeFocused()

  await expect(page.getByRole('radio', { name: /Regulations.gov/ })).toBeChecked()
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('5 of 5 loaded comments'),
  ).toBeVisible({ timeout: 45_000 })
  await expect(page.getByText(/Loaded directly from Regulations.gov/)).toBeVisible()
  await expect(page.getByRole('button', { name: /Check against Regulations.gov/ })).toHaveCount(0)
  expect(api.requests).toBeGreaterThan(0)
})

test('a check is offered only with a key', async ({ page, context }) => {
  await archive(context)
  await open(page, documentA)
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(page.getByRole('button', { name: /Connect an API key to check/ })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Check against Regulations.gov', exact: true })).toHaveCount(
    0,
  )
})

/** Load the docket with a key and start a check. */
async function check(page: Page, { limit = '' } = {}) {
  await addKey(page)
  await open(page, docket, { promiseIntegration: true })
  test.skip(
    !(await page.evaluate(() => 'Suspending' in WebAssembly && 'promising' in WebAssembly)),
    'This browser does not support JSPI acquisition.',
  )
  await page.locator('.load-options summary').click()
  await page.getByLabel('Keep collection progress').check()
  if (limit) await page.getByLabel('Comment limit').fill(limit)
  await page.getByRole('button', { name: 'Load comments' }).click()
  await page.getByRole('button', { name: 'Check against Regulations.gov', exact: true }).click()
}

const comments = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, n) => comment(from + n))

for (const [name, listedComments, kept] of [
  // Comments 31 to 39 are on the second document.
  ['one of two documents', comments(1, 30), 9],
  ['every document', [], 39],
] as const) {
  test(`an empty listing for ${name} removes nothing`, async ({ page, context }) => {
    await archive(context)
    await officialApi(context, [...listedComments])
    await check(page)
    await expect(page.getByText(/Checked against Regulations.gov on .*:/)).toContainText(
      `${kept} could not be checked and were kept as loaded`,
      { timeout: 45_000 },
    )
    await expect(
      page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
    ).toBeVisible()
  })
}

test('many removals need agreement, and stopping leaves the collection alone', async ({ page, context }) => {
  await archive(context)
  // Comments 11 to 30 are no longer listed, and nothing needs fetching.
  const api = await officialApi(context, [...comments(1, 10), ...comments(31, 39)])
  await check(page)
  const keep = page.getByRole('button', { name: 'Keep them' })
  await expect(keep).toBeFocused({ timeout: 45_000 })
  await expect(page.getByText('no longer listed by Regulations.gov: 20.')).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Stop check' }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Check stopped' })).toBeVisible()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  await expect(page.getByText(/Checked against Regulations.gov on/)).toHaveCount(0)

  await page.getByRole('button', { name: 'Retry check' }).click()
  await keep.click()
  const result = page.getByText(/Checked against Regulations.gov on .*:/)
  await expect(result).toContainText('20 could not be checked')
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()

  await page.getByRole('button', { name: 'Check against Regulations.gov', exact: true }).click()
  await page.getByRole('button', { name: 'Remove 20 comments' }).click()
  await expect(result).toContainText('20 no longer listed by Regulations.gov and removed')
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('19 of 19 loaded comments'),
  ).toBeVisible()
  expect(api.details).toEqual([])
})

test('fetching and removing are agreed to together', async ({ page, context }) => {
  await archive(context)
  await officialApi(context, [...comments(1, 10), ...comments(31, 39), ...comments(41, 46)])
  await check(page)
  await expect(page.getByRole('button', { name: 'Keep them and fetch 6' })).toBeVisible({
    timeout: 45_000,
  })
  await page.getByRole('button', { name: 'Remove 20 comments and fetch 6' }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('25 of 25 loaded comments'),
  ).toBeVisible()
})

test('a check with many documents asks before listing comments', async ({ page, context }) => {
  await archive(context)
  const api = await officialApi(context, comments(1, 39), { extraDocuments: 30 })
  await check(page)
  const list = page.getByRole('button', { name: 'List comments' })
  await expect(list).toBeFocused({ timeout: 45_000 })
  await expect(page.getByText('32 documents takes about 32 API requests')).toBeVisible()
  expect(api.commentLists).toBe(0)
  await page.getByRole('button', { name: 'Stop check' }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Check stopped' })).toBeVisible()
  expect(api.commentLists).toBe(0)

  await page.getByRole('button', { name: 'Retry check' }).click()
  await list.click()
  await expect(page.getByText(/Checked against Regulations.gov on .*:/)).toContainText('0 comments added')
  expect(api.commentLists).toBe(32)
})

test('loading more after a check keeps a record of the check', async ({ page, context }) => {
  await archive(context)
  await officialApi(context, comments(1, 39))
  await check(page, { limit: '10' })
  await expect(page.getByText(/Checked against Regulations.gov on .*:/)).toBeVisible({ timeout: 45_000 })
  await page.getByRole('button', { name: /^Load all \(/ }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  const note = page.getByText(
    /Some comments were checked against Regulations.gov on .*, before more were loaded/,
  )
  await expect(note.filter({ visible: true })).toBeVisible()
  await expect(page.getByText('Refreshing drops the results of the check.')).toBeVisible()
  await page.reload()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('39 of 39 loaded comments'),
  ).toBeVisible()
  await expect(note.filter({ visible: true })).toBeVisible()
  await page.getByText('About this dataset', { exact: true }).click()
  await expect(note).toHaveCount(2)
})

test('an invalid comment limit opens the closed options instead of failing silently', async ({
  page,
  context,
}) => {
  await archive(context)
  await open(page)
  const options = page.locator('.load-options summary')
  await options.click()
  await page.getByLabel('Comment limit').fill('0')
  await options.click()
  await expect(options).toContainText('check the comment limit')
  await page.getByRole('button', { name: 'Load comments' }).click()
  await expect(page.getByLabel('Comment limit')).toBeFocused()
})
