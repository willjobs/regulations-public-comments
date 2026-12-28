import { expect, test, type BrowserContext } from '@playwright/test'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { Dataset } from '../src/contracts'
import { readSnapshot } from '../src/snapshot'
import { emptyMirror } from './fixtures/mirror'

test('discovery opens a verified featured analysis and keeps it available when preparing a full refresh', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  const fixture = JSON.parse(await readFile('tests/fixtures/snapshot.json', 'utf8'))
  fixture.dataset.provenance.sourceTotal = 6452
  fixture.dataset.provenance.sampling = 'random'
  fixture.dataset.postedCounts = [
    ['2025-04-01', 6000],
    ['2025-04-02', 452],
  ]
  fixture.dataset.records[0].text = 'A resident&#39;s view &sect; 110.<br/><br/>It&rsquo;s important.'
  fixture.dataset.title =
    'Additional Reconsideration Standards of Performance for New, Reconstructed, and Modified Sources and Emissions Guidelines for Existing Sources: Oil and Natural Gas Sector Climate Review'
  const docketUrl = fixture.dataset.source.replace('/document/', '/docket/').replace(/-\d+$/, '')
  fixture.dataset.officialSummary = {
    text: 'The agency proposes new monitoring requirements.',
    url: docketUrl,
  }
  const bytes = Buffer.from(JSON.stringify(fixture))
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
            sourceTotal: 6452,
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
  const apiRequests: string[] = []
  page.on('request', (request) => {
    if (/api\.regulations\.gov|\/runtime\//.test(request.url())) apiRequests.push(request.url())
  })
  await page.goto('./')
  const featured = page.getByRole('region', { name: 'Featured analysis' })
  const title = featured.getByRole('heading', { name: snapshot.title, exact: true })
  const chart = featured.locator('.activity-preview')
  await expect(title).toBeVisible()
  await expect(chart).toContainText('Covers all 6,452 published comments')
  await expect(chart).not.toContainText('Sample of')
  await expect(featured).toContainText('Sample of 3 from 6,452 published comments on one document')
  const titleBounds = (await title.boundingBox())!
  const chartBounds = (await chart.boundingBox())!
  const cardBounds = (await featured.boundingBox())!
  expect(titleBounds.width).toBeGreaterThan(cardBounds.width * 0.85)
  expect(chartBounds.y).toBeGreaterThan(titleBounds.y + titleBounds.height)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(chart).toBeVisible()
  await expect(page.getByText(/3 comments posted/)).toBeVisible()
  await expect(page.getByText(/Feed may be out of date/)).toBeVisible()
  // Categories without rows have no tab.
  await expect(page.getByRole('button', { name: 'Emerging activity', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Recent activity', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Open example' })).toHaveCount(0)
  await expect(featured.getByRole('link', { name: 'Official page on Regulations.gov' })).toHaveAttribute(
    'href',
    url,
  )
  await featured.getByRole('link', { name: 'Explore the analysis' }).click()
  const summary = page.getByRole('complementary', { name: 'Docket summary' })
  await expect(summary).toContainText('The agency proposes new monitoring requirements.')
  await expect(summary.getByRole('link')).toHaveAttribute('href', docketUrl)
  await expect(page.getByRole('button', { name: 'Overview', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await page.getByRole('button', { name: 'Comments', exact: true }).click()
  await expect(page.locator('.record .original').first()).toHaveText(
    "A resident's view § 110. It’s important.",
  )
  await expect(page.locator('.record .original').first()).toHaveJSProperty(
    'textContent',
    "A resident's view § 110.\n\nIt’s important.",
  )
  await page.getByRole('button', { name: 'Public Comment Explorer', exact: true }).click()
  await featured.getByRole('link', { name: snapshot.title, exact: true }).click()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Overview' })).toBeVisible()
  await page.getByRole('button', { name: 'Export', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Export comments' })).toContainText(
    'Sample of 3 from 6,452 published comments on one document',
  )
  await page.getByRole('button', { name: 'Close export' }).click()
  expect(apiRequests).toEqual([])
  await expect(page).toHaveURL(/featured=water/)
  await page.reload()
  await expect(page.getByRole('heading', { name: snapshot.title })).toBeVisible()
  // The archive lacks this document, which leaves the official API.
  await emptyMirror(page)
  await page.getByText('About this dataset', { exact: true }).click()
  await page.getByRole('button', { name: 'Get latest comments for this document' }).click()
  await expect(page.getByRole('button', { name: 'Confirm collection' })).toBeDisabled()
  await expect(page.getByText(/The snapshot recorded 6,452 public comments/)).toBeVisible()
  await expect(page.getByText('Export', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  // Where the archive has the document, the latest comments load without a key.
  await page.getByRole('button', { name: 'Keep browsing' }).click()
  const docket = id.slice(0, id.lastIndexOf('-'))
  const folder = `raw-data/${docket.split('-')[0]}/${docket}/text-${docket}/`
  const files: Record<string, object> = {
    [`${folder}documents/${id}.json`]: {
      data: { id, type: 'documents', attributes: { title: 'Archive title', objectId: 'obj' } },
    },
    [`${folder}comments/${docket}-9001.json`]: {
      data: {
        id: `${docket}-9001`,
        type: 'comments',
        attributes: { commentOnDocumentId: id, comment: 'A newer fictional comment.' },
      },
    },
  }
  await page.route('https://mirrulations.s3.amazonaws.com/**', (route) => {
    const headers = { 'Access-Control-Allow-Origin': '*' }
    const address = new URL(route.request().url())
    if (address.searchParams.get('list-type') !== '2') {
      const body = files[decodeURIComponent(address.pathname.slice(1))]
      return route.fulfill(body ? { headers, json: body } : { headers, status: 404 })
    }
    const contents = Object.keys(files)
      .filter((key) => key.startsWith(address.searchParams.get('prefix')!))
      .map((key) => `<Contents><Key>${key}</Key><LastModified>2025-05-02T00:00:00Z</LastModified></Contents>`)
    return route.fulfill({
      headers,
      body: `<ListBucketResult><IsTruncated>false</IsTruncated>${contents.join('')}</ListBucketResult>`,
    })
  })
  await page.getByRole('button', { name: 'Get latest comments for this document' }).click()
  await expect(page.getByRole('radio', { name: /no key needed/ })).toBeChecked()
  await page.getByRole('button', { name: 'Load comments', exact: true }).click()
  await expect(
    page.getByLabel('Active filters', { exact: true }).getByText('1 of 1 loaded comment'),
  ).toBeVisible()
  await expect(page.getByText(/From the Mirrulations archive/)).toBeVisible()
  expect(apiRequests.filter((request) => request.includes('api.regulations.gov'))).toEqual([])
})

test('a ranked discussion without a snapshot opens inside Explorer only when chosen', async ({ page }) => {
  const document = 'EPA-HQ-2024-0001-0001'
  const title = 'Water monitoring for public systems'
  const official = `https://www.regulations.gov/document/${document}`
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().startsWith('https://api.regulations.gov/')) requests.push(request.url())
  })
  await page.route('**/featured.json', (route) => route.fulfill({ status: 404 }))
  await page.route('**/discovery.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        generatedAt: '2025-05-01T12:00:00Z',
        endExclusive: '2025-05-01',
        candidateCount: 1,
        categories: {
          active: [
            { id: document, url: official, title, agency: 'EPA', scope: 'document', total: 25, recent: 25 },
          ],
          emerging: [],
          repeated: [],
          diverse: [],
        },
      },
    }),
  )
  await page.goto('./')
  await expect(page.getByText(/No analysis yet/)).toBeVisible()
  await expect(page.getByRole('button', { name: title, exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: `Official page for ${document}` })).toHaveAttribute(
    'href',
    official,
  )
  await expect(page.getByRole('button', { name: 'Search →', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Open example' })).toHaveCount(0)
  expect(requests).toEqual([])
})

test('loading pages animate while discovery waits and respect reduced motion', async ({ page }) => {
  let finishDiscovery!: () => void
  const pending = new Promise<void>((resolve) => {
    finishDiscovery = resolve
  })
  await page.route('**/featured.json', (route) => route.fulfill({ status: 404 }))
  await page.route('**/discovery.json', async (route) => {
    await pending
    await route.fulfill({ status: 404 })
  })
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  try {
    await page.goto('./')
    const status = page.getByRole('status').filter({ hasText: 'Loading discussions' })
    const indicator = status.locator('[aria-hidden=true]')
    const pageIcon = indicator.locator('span').first()
    await expect(indicator).toBeVisible()
    await expect(pageIcon).not.toHaveCSS('animation-name', 'none')
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect(pageIcon).toHaveCSS('animation-name', 'none')
    await expect(status).toContainText('Loading discussions')
  } finally {
    finishDiscovery()
  }
  const unavailable = page.getByRole('status').filter({ hasText: 'Discovery is currently unavailable.' })
  await expect(unavailable).toBeVisible()
  await expect(unavailable.locator('[aria-hidden=true]')).toHaveCount(0)
})

test('every published analysis is an open card with a real link that works in a new tab', async ({
  page,
  context,
}) => {
  const card = (id: string, document: string) => ({
    id,
    document,
    title: `Synthetic analysis ${id}`,
    agency: 'SYN',
    date: '2025-05-01',
    records: 3,
    insight: 'A fictional insight.',
    sha256: '0'.repeat(64),
  })
  const downloads: string[] = []
  page.on('request', (request) => {
    if (/\/featured\//.test(request.url())) downloads.push(request.url())
  })
  await context.route('**/featured.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        datasets: [
          { ...card('first', 'SYN-2025-0001-0001'), commentEnd: '2024-07-22' },
          card('second', 'SYN-2025-0002-0001'),
        ],
      },
    }),
  )
  await context.route('**/discovery.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        generatedAt: '2025-05-01T12:00:00Z',
        endExclusive: '2025-05-01',
        candidateCount: 0,
        categories: { active: [], emerging: [], repeated: [], diverse: [] },
      },
    }),
  )
  await context.route('**/featured/*.json', (route) => route.fulfill({ status: 404 }))
  await page.goto('./')
  const more = page.getByRole('list', { name: 'Published analyses' })
  const title = more.getByRole('link', { name: 'Synthetic analysis second' })
  await expect(title).toHaveAttribute('href', './?data=snapshot&featured=second')
  await expect(more.getByRole('link')).toHaveCount(2)
  // Cards give the docket's deadline, never the day the analysis was built.
  await expect(more.getByText('Comments closed July 22, 2024')).toBeVisible()
  await expect(more.getByText('2025-05-01')).toHaveCount(0)
  await expect(page.getByText('No recent docket highlights are available right now.')).toBeVisible()
  // Only the lead snapshot is downloaded. Other cards use the manifest.
  expect(downloads).toHaveLength(1)
  expect(downloads[0]).toContain('/featured/first-')
  const popup = context.waitForEvent('page')
  await title.click({ modifiers: ['ControlOrMeta'] })
  await expect(await popup).toHaveURL(/data=snapshot&featured=second/)
  await expect(page).not.toHaveURL(/featured=second/)
})

test('a topic search sends one request on submit and keeps local matches when the limit is reached', async ({
  page,
  context,
}) => {
  const requests: { url: URL; key?: string }[] = []
  let status = 200
  await context.route('https://api.regulations.gov/**', (route) => {
    const request = route.request()
    if (request.method() === 'OPTIONS')
      return route.fulfill({
        status: 204,
        headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': 'x-api-key' },
      })
    requests.push({ url: new URL(request.url()), key: request.headers()['x-api-key'] })
    return route.fulfill({
      status,
      headers: { 'access-control-allow-origin': '*' },
      json: {
        data: [
          {
            id: 'SYN-2025-0007-0001',
            type: 'documents',
            attributes: {
              title: '<img src=x> Fictional wetland rule',
              documentType: 'Proposed Rule',
              docketId: 'SYN-2025-0007',
              agencyId: 'SYN',
              postedDate: '2025-04-02T04:00:00Z',
              commentEndDate: '2025-07-14T03:59:59Z',
            },
          },
        ],
      },
    })
  })
  await context.route('**/featured.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        datasets: [
          {
            id: 'syn',
            document: 'SYN-2025-0001-0001',
            title: 'Synthetic wetland analysis',
            agency: 'SYN',
            date: '2025-05-01',
            records: 3,
            insight: 'A fictional insight.',
            sha256: '0'.repeat(64),
          },
        ],
      },
    }),
  )
  await context.route('**/featured/*.json', (route) => route.fulfill({ status: 404 }))
  await context.route('**/discovery.json', (route) => route.fulfill({ status: 404 }))
  await page.goto('./')
  const box = page.getByRole('textbox', { name: /enter a docket ID/ })
  await box.pressSequentially('wetland')
  const results = page.getByRole('region', { name: 'Search results' })
  await expect(results.getByRole('link', { name: 'Synthetic wetland analysis' })).toBeVisible()
  expect(requests).toHaveLength(0)
  await box.press('Enter')
  await expect(results.getByRole('button', { name: '<img src=x> Fictional wetland rule' })).toBeVisible()
  await expect(results).toContainText('Comment deadline Jul 13, 2025')
  expect(requests).toHaveLength(1)
  expect(requests[0].key).toBe('DEMO_KEY')
  expect(requests[0].url.searchParams.get('page[size]')).toBe('25')

  status = 429
  await box.fill('wetland analysis')
  await box.press('Enter')
  const notice = results.getByRole('status')
  await expect(notice).toContainText("You've reached the limit for searching without a key.")
  const match = results.getByRole('link', { name: 'Synthetic wetland analysis' })
  await expect(match).toBeVisible()
  // Explorer's own results come first, with the limit notice below them.
  expect((await notice.boundingBox())!.y).toBeGreaterThan((await match.boundingBox())!.y)
  await expect(results.getByRole('link', { name: 'Search on Regulations.gov' })).toHaveAttribute(
    'href',
    'https://www.regulations.gov/search?filter=wetland%20analysis',
  )
  await results.getByRole('button', { name: 'Use your own API key' }).click()
  await expect(page.locator('#api-key')).toBeFocused()
})

test('the title follows the view and sharing uses the preview page only for a plain overview', async ({
  page,
  context,
}) => {
  const snapshot = JSON.parse(await readFile('tests/fixtures/snapshot.json', 'utf8'))
  const bytes = JSON.stringify(snapshot)
  const dataset = snapshot.dataset
  await context.route('**/featured.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        datasets: [
          {
            id: 'syn',
            document: dataset.source.split('/').at(-1),
            title: dataset.title,
            agency: 'SYN',
            date: dataset.snapshot,
            records: dataset.records.length,
            sourceTotal: dataset.provenance.sourceTotal,
            insight: 'A fictional insight.',
            sha256: createHash('sha256').update(bytes).digest('hex'),
            page: 'analyses/syn/',
          },
        ],
      },
    }),
  )
  await context.route('**/featured/*.json', (route) => route.fulfill({ body: bytes }))
  await page.goto('./?data=snapshot&featured=syn')
  await expect(page).toHaveTitle(`${dataset.title}: Overview | Public Comment Explorer`)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: /Share/ })
  await expect(dialog.getByRole('textbox')).toHaveValue(
    new URL('analyses/syn/', page.url().split('?')[0]).href,
  )
  await dialog.getByRole('button', { name: 'Close share' }).click()
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  await expect(page).toHaveTitle(`${dataset.title}: Topics | Public Comment Explorer`)
  await page.getByRole('button', { name: 'Share', exact: true }).click()
  await expect(dialog.getByRole('textbox')).toHaveValue(/view=topics/)
})

const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': 'x-api-key' }

async function publish(context: BrowserContext, fixture: { dataset: Dataset }) {
  const bytes = JSON.stringify(fixture)
  const dataset = fixture.dataset
  const sha256 = createHash('sha256').update(bytes).digest('hex')
  await context.route('**/featured.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        datasets: [
          {
            id: 'syn',
            document: dataset.source!.split('/').at(-1),
            title: dataset.title,
            agency: 'SYN',
            date: dataset.snapshot,
            records: dataset.records.length,
            sourceTotal: dataset.provenance?.sourceTotal,
            insight: 'A fictional insight.',
            sha256,
          },
        ],
      },
    }),
  )
  await context.route('**/featured/*.json', (route) => route.fulfill({ body: bytes }))
  await context.route('**/discovery.json', (route) => route.fulfill({ status: 404 }))
}

const readFixture = async () => JSON.parse(await readFile('tests/fixtures/snapshot.json', 'utf8'))

test('an older sample keeps one short note in a single column on the home page', async ({
  page,
  context,
}) => {
  const fixture = await readFixture()
  fixture.dataset.provenance.sourceTotal = 6452
  await publish(context, fixture)
  await page.goto('./')
  const featured = page.getByRole('region', { name: 'Featured analysis' })
  await expect(featured.getByText('This older sample cannot show daily activity.')).toHaveCount(1)
  await expect(featured.getByText(/Sample of 3 from 6,452/)).toHaveCount(1)
  await expect(featured.locator('.activity-preview')).toHaveCount(0)
  const card = (await featured.boundingBox())!
  const text = (await featured.locator('.featured-details').boundingBox())!
  expect(text.width).toBeGreaterThan(card.width * 0.85)
})

test('Back restores a home search without sending it again', async ({ page, context }) => {
  const searches: string[] = []
  await emptyMirror(context)
  const found = (id: string, title: string) => ({
    id,
    type: 'documents',
    attributes: { title, documentType: 'Proposed Rule', docketId: id.replace(/-\d+$/, ''), agencyId: 'SYN' },
  })
  await context.route('https://api.regulations.gov/**', (route) => {
    const request = route.request()
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors })
    if (!new URL(request.url()).searchParams.has('filter[searchTerm]'))
      return route.fulfill({ status: 404, headers: cors })
    searches.push(request.url())
    return route.fulfill({
      headers: cors,
      json: {
        data: [
          found('SYN-2025-0007-0001', 'Fictional wetland rule'),
          found('SYN_FRDOC_0001-0002', 'Fictional wetland notice'),
        ],
      },
    })
  })
  const fixture = await readFixture()
  fixture.dataset.title = 'Synthetic wetland analysis'
  await publish(context, fixture)
  await page.goto('./')
  const box = page.getByRole('textbox', { name: /enter a docket ID/ })
  const results = page.getByRole('region', { name: 'Search results' })
  const home = page.url()
  await box.fill('wetland')
  await box.press('Enter')
  const rule = results.getByRole('button', { name: 'Fictional wetland rule' })
  await expect(rule).toBeVisible()
  await expect(results.getByText('Analysis available')).toBeVisible()
  const elsewhere = results.getByRole('listitem').filter({ hasText: 'Fictional wetland notice' })
  await expect(elsewhere).toContainText('Opens on Regulations.gov')
  await expect(elsewhere.getByRole('link')).toHaveCount(1)

  await results.getByRole('link', { name: 'Explore the analysis' }).click()
  await expect(page.getByRole('region', { name: 'Overview' })).toBeVisible()
  await page.goBack()
  await expect(box).toHaveValue('wetland')
  await expect(rule).toBeVisible()
  expect(page.url()).toBe(home)

  await rule.click()
  await expect(box).toHaveValue('SYN-2025-0007-0001')
  await page.goBack()
  await expect(box).toHaveValue('wetland')
  await expect(rule).toBeVisible()
  expect(searches).toHaveLength(1)

  // A reload empties the cache, so the term returns but nothing is sent.
  await page.reload()
  await expect(box).toHaveValue('wetland')
  await expect(results.getByRole('link', { name: 'Explore the analysis' })).toBeVisible()
  await expect(rule).toHaveCount(0)
  expect(searches).toHaveLength(1)

  await page.getByRole('button', { name: 'Public Comment Explorer', exact: true }).click()
  await expect(box).toHaveValue('')
})

test('a topic row opens three collapsed comments at a time', async ({ page, context }) => {
  const fixture = await readFixture()
  const ids = Array.from({ length: 8 }, (_, i) => `SYN-2025-0001-00${10 + i}`)
  fixture.dataset.records = ids.map((id, i) => ({
    ...fixture.dataset.records[0],
    id,
    source: `https://www.regulations.gov/comment/${id}`,
    text: `Fictional comment ${i}. ${'The creek needs a public schedule. '.repeat(12)}`,
    attachmentLinks: [],
  }))
  fixture.dataset.messages = ids.map((id, i) => ({
    representative: id,
    members: [id],
    topic: 'a',
    point: [i / 10, i / 10],
  }))
  fixture.dataset.topics = fixture.dataset.topics.slice(0, 1)
  Object.assign(fixture.dataset.provenance, { recordLimit: 8, passageCount: 8 })
  await publish(context, fixture)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./?data=snapshot&featured=syn')
  await page.getByRole('button', { name: 'Topics', exact: true }).click()
  const row = page.locator('button.rank-row').first()
  await row.click()
  const details = page.locator('.topic-evidence')
  await expect(details.locator('.record')).toHaveCount(3)
  await expect(details.getByText('Read full comment')).toHaveCount(3)
  await expect(details.getByText('Page 1')).toBeVisible()
  await details.getByRole('button', { name: 'Next' }).click()
  await details.getByRole('button', { name: 'Next' }).click()
  await expect(details.locator('.record')).toHaveCount(2)
  await expect(details.getByRole('button', { name: 'Next' })).toBeDisabled()
})

test('an older feed with retired rankings shows only the two activity tabs', async ({ page }) => {
  const id = 'SYN-2025-0009-0001'
  const row = {
    id,
    url: `https://www.regulations.gov/document/${id}`,
    title: 'Fictional trail rule',
    agency: 'SYN',
    scope: 'document',
    total: 90,
    recent: 40,
    prior: 10,
    increase: 30,
    growth: 3,
    repeatShare: 0.5,
    repeated: 45,
    analyzable: 90,
    analyzedAt: '2025-05-01T00:00:00Z',
    distinct: 60,
    assigned: 50,
    topicCount: 3,
  }
  await page.route('**/featured.json', (route) => route.fulfill({ status: 404 }))
  await page.route('**/discovery.json', (route) =>
    route.fulfill({
      json: {
        schemaVersion: 1,
        generatedAt: '2025-05-01T12:00:00Z',
        endExclusive: '2025-05-01',
        candidateCount: 1,
        categories: { active: [row], emerging: [row], repeated: [row], diverse: [row] },
      },
    }),
  )
  await page.goto('./')
  const tabs = page.getByRole('group', { name: 'Discovery category' }).getByRole('button')
  await expect(tabs).toHaveText(['Recent activity', 'Emerging activity'])
  await expect(page.getByText('40 comments posted in seven days')).toBeVisible()
  await tabs.nth(1).click()
  await expect(page.getByText('40 comments posted, up 30 (300%)')).toBeVisible()
  await expect(page.getByText(/repeated wording ·|themes/)).toHaveCount(0)
})
