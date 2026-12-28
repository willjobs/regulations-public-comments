import { expect, test, type BrowserContext, type Page } from '@playwright/test'
import { createHash } from 'node:crypto'
import { fullSnapshot } from './fixtures/full'

async function publish(context: BrowserContext, entries = 1, change: object = {}) {
  const fixture = fullSnapshot()
  const dataset = fixture.dataset
  Object.assign(dataset.fullAnalysis, change)
  const bytes = JSON.stringify(fixture)
  const sha256 = createHash('sha256').update(bytes).digest('hex')
  const entry = (i: number) => ({
    id: i ? `other-${i}` : 'syn',
    document: i ? `SYN-2025-00${10 + i}-0001` : dataset.source.split('/').at(-1),
    title: i ? `Fictional rule ${i}` : dataset.title,
    agency: 'SYN',
    date: dataset.snapshot,
    records: dataset.records.length,
    sourceTotal: 6452,
    insight: 'A fictional insight.',
    sha256,
  })
  await context.route('**/featured.json', (route) =>
    route.fulfill({
      json: { schemaVersion: 1, datasets: Array.from({ length: entries }, (_, i) => entry(i)) },
    }),
  )
  await context.route('**/featured/*.json', (route) => route.fulfill({ body: bytes }))
  await context.route('**/discovery.json', (route) => route.fulfill({ status: 404 }))
}

const fits = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0)

for (const width of [390, 1280]) {
  test(`exact totals lead and the readable sample is labelled at ${width} px`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: 900 })
    await publish(context)
    await page.goto('./')
    const featured = page.getByRole('region', { name: 'Featured analysis' })
    await expect(featured).toContainText('All 6,452 comments counted · 3 to read')
    await featured.getByRole('link', { name: 'Explore the analysis' }).click()

    await expect(
      page.getByRole('heading', { name: '78% of comments closely match one of two texts.' }),
    ).toBeVisible()
    await expect(page.getByText('3 to read · totals cover 6,452 comments')).toBeVisible()
    await page.getByText('About this dataset').click()
    await expect(page.getByText('12 comments are counted but not shown', { exact: false })).toBeVisible()
    await expect(page.getByText(/Checked against Regulations.gov on May 2, 2025/)).toBeVisible()
    await fits(page)

    const tabs = page.locator('.analysis-tabs button')
    await tabs.nth(2).click()
    const groups = page.locator('button.rank-row')
    await expect(groups).toHaveCount(3)
    await expect(groups.first()).toContainText('4,000 comments · 66.7%')
    await expect(groups.first()).toContainText('Posted Apr 1, 2025 to Apr 2, 2025')
    await groups.first().press('Enter')
    await expect(page.getByRole('heading', { name: 'Representative comment' })).toBeFocused()
    await expect(
      page.getByRole('heading', { name: 'Comments you can read from this group (2)' }),
    ).toBeVisible()
    await groups.nth(1).click()
    await expect(page.getByRole('heading', { name: 'Wording these comments share' })).toBeVisible()
    await expect(page.locator('.group-evidence')).toContainText('Please keep the creek public.')
    await expect(page.locator('.group-evidence')).not.toContainText('<br')
    await expect(page.getByText('None of the comments you can read here belong to this group.')).toBeVisible()
    await fits(page)
    await page.reload()
    await expect(page.getByRole('heading', { name: 'Wording these comments share' })).toBeVisible()
    await groups.nth(2).click()
    await expect(page.getByRole('heading', { name: 'No example text' })).toBeVisible()

    await tabs.nth(3).click()
    const topics = page.locator('.view .ranked button.rank-row')
    await expect(topics).toHaveCount(3)
    await expect(topics.last()).toContainText('Not in the topics listed')
    await expect(
      page.getByText('300 comments are only an attachment.', { exact: false }).last(),
    ).toBeVisible()
    await topics.filter({ hasText: '4,500 comments' }).click()
    await expect(page.locator('.topic-evidence')).toContainText('A resident’s view.')
    await expect(page.getByRole('heading', { name: 'Map of the comments you can read' })).toBeVisible()
    await fits(page)
    await page.reload()
    await expect(page.locator('.topic-evidence')).toContainText('Water matters.')

    await page.getByRole('button', { name: /^Read \d+ comments? available on this topic/ }).click()
    await expect(page.getByText(/Filters and search work on the 3 comments you can read here/)).toBeVisible()
    await expect(
      page.getByLabel('Active filters', { exact: true }).getByText(/of 3 sampled comments/),
    ).toBeVisible()
    await tabs.nth(0).click()
    await expect(page.getByRole('region', { name: 'Overview' })).toContainText(/sampled\s+comments/)
    await expect(page.getByText('4,700 of 6,000')).toHaveCount(0)
    await page.getByRole('button', { name: 'Export', exact: true }).click()
    await expect(page.getByText(/This export holds only the comments you can read here/)).toBeVisible()
    await fits(page)
  })
}

test('the home page library shows eight analyses, filters them and reveals the rest', async ({
  page,
  context,
}) => {
  await publish(context, 11)
  const downloads: string[] = []
  page.on('request', (request) => {
    if (/\/featured\//.test(request.url())) downloads.push(request.url())
  })
  await page.goto('./')
  const list = page.getByRole('list', { name: 'Published analyses' })
  await expect(list.getByRole('listitem')).toHaveCount(8)
  await expect(list.getByRole('listitem').first()).toContainText('SYN · 6,452 comments')
  const filter = page.getByRole('searchbox', { name: /Filter analyses/ })
  await filter.fill('rule 10')
  await expect(list.getByRole('listitem')).toHaveCount(1)
  await expect(page.getByText('1 of 11 analyses match.')).toBeVisible()
  await filter.fill('')
  await page.getByRole('button', { name: 'Show all 11' }).press('Enter')
  await expect(list.getByRole('listitem')).toHaveCount(11)
  await expect(list.getByRole('link', { name: 'Fictional rule 8' })).toBeFocused()
  expect(downloads).toHaveLength(1)
})

for (const width of [390, 1280]) {
  test(`an analysis opens at the top and Back returns to the same place at ${width} px`, async ({
    page,
    context,
  }) => {
    await page.setViewportSize({ width, height: 600 })
    await publish(context, 11)
    await page.goto('./')
    const scrolled = () => page.evaluate(() => Math.round(window.scrollY))
    const card = page.getByRole('list', { name: 'Published analyses' }).getByRole('link').first()
    await card.evaluate((element) => element.scrollIntoView({ block: 'center' }))
    const before = await scrolled()
    expect(before).toBeGreaterThan(200)

    await card.click()
    await expect(page.getByRole('region', { name: 'Overview' })).toBeVisible()
    await expect.poll(scrolled).toBe(0)

    await page.goBack()
    await expect(card).toBeVisible()
    await expect.poll(scrolled).toBe(before)

    await card.click()
    await expect(page.getByRole('region', { name: 'Overview' })).toBeVisible()
    await page.getByRole('button', { name: 'Public Comment Explorer', exact: true }).click()
    await expect(card).toBeVisible()
    await expect.poll(scrolled).toBe(0)
  })
}

test('a standout word opens the comments that mention it', async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 900 })
  await publish(context, 1, {
    groups: [],
    words: [{ term: 'waters', query: 'water', count: 3000 }],
  })
  await page.goto('./')
  await page
    .getByRole('region', { name: 'Featured analysis' })
    .getByRole('link', { name: 'Explore the analysis' })
    .click()
  await expect(page.getByRole('heading', { name: 'Words that stand out' })).toBeVisible()
  await fits(page)
  await page.getByRole('button', { name: 'waters 50%' }).click()
  await expect(page.locator('#comments-heading')).toBeFocused()
  await expect(page.getByRole('button', { name: /search · water/ })).toBeVisible()
  await expect(page.locator('mark').first()).toHaveText(/water/i)
})
