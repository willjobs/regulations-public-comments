import { cleanup, fireEvent, render, screen } from '@testing-library/svelte'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { Discussion, Featured } from '../src/discovery'
import {
  hasCachedSearch,
  isReference,
  localMatches,
  onePerDocket,
  readDocuments,
  searchDocuments,
} from '../src/search'
import TopicSearch from '../src/TopicSearch.svelte'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const analysis: Featured = {
  id: 'syn',
  document: 'SYN-2025-0001-0001',
  title: 'Synthetic grazing schedule',
  agency: 'SYN',
  date: '2025-05-01',
  records: 2,
  insight: 'Fictional.',
  sha256: '0'.repeat(64),
}

const row = (
  id: string,
  documentType: string,
  docketId: string | null,
  title = 'Fictional water notice',
) => ({
  id,
  type: 'documents',
  attributes: {
    title,
    documentType,
    docketId,
    agencyId: 'SYN',
    postedDate: '2025-04-02T04:00:00Z',
    commentEndDate: '2025-07-14T03:59:59Z',
  },
})

describe('reference detection', () => {
  test('opens URLs and IDs directly and searches for words', () => {
    for (const text of [
      'https://www.regulations.gov/docket/SYN-2025-0001',
      'regulations.gov/document/SYN-2025-0001-0001',
      'www.example.org',
      ' syn-2025-0001 ',
      'SYN-2025-0001-0001',
      'DOI_FRDOC-2025-0001',
      'SYN-2025-x',
    ])
      expect(isReference(text), text).toBe(true)
    for (const text of ['grazing', 'public lands 2025', 'PFAS', '2025 budget', 'first-generation farmers'])
      expect(isReference(text), text).toBe(false)
  })
})

describe('search results', () => {
  test('matches published analyses before the discovery feed, without repeating them', () => {
    const rows = [
      { id: analysis.document, title: analysis.title, agency: 'SYN' },
      { id: 'SYN-2025-0002-0001', title: 'Grazing fees', agency: 'SYN' },
      { id: 'SYN-2025-0002-0001', title: 'Grazing fees', agency: 'SYN' },
      { id: 'SYN-2025-0003-0001', title: 'Water', agency: 'SYN' },
    ] as Discussion[]
    const found = localMatches('  Grazing syn ', [analysis], rows)
    expect(found.analyses).toEqual([analysis])
    expect(found.others.map((item) => item.id)).toEqual(['SYN-2025-0002-0001'])
    expect(localMatches(' ', [analysis], rows)).toEqual({ analyses: [], others: [] })
  })

  test('keeps one document per docket, with Eastern dates', () => {
    const results = readDocuments({
      data: [
        row('SYN-2025-0009-0002', 'Rule', 'SYN-2025-0009'),
        row('SYN-2025-0009-0001', 'Proposed Rule', 'SYN-2025-0009'),
        row('SYN-2025-0009-0003', 'Proposed Rule', 'SYN-2025-0009'),
        row('SYN-2025-0001-0005', 'Notice', null),
        row('SYN-2025-0001-0001', 'Rule', 'SYN-2025-0001'),
        row('../bad', 'Rule', null),
        row('SYN-2025-0004-0001', 'Other', null),
        { id: 'SYN-2025-0004-0002' },
      ],
    })
    expect(results).toHaveLength(5)
    expect(results[0]).toMatchObject({ posted: '2025-04-02', commentEnd: '2025-07-13' })
    expect(onePerDocket(results, [analysis]).map((item) => item.id)).toEqual([
      'SYN-2025-0001-0001',
      'SYN-2025-0009-0001',
    ])
    expect(() => readDocuments({ data: 'no' })).toThrow()
    expect(() => readDocuments(null)).toThrow()
  })

  test('sends the key in a header once and caches the answer', async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json({ data: [] }))
    vi.stubGlobal('fetch', fetch)
    await searchDocuments('  Wild   Rivers ', 'SYNTHETIC-KEY')
    await searchDocuments('wild rivers', 'SYNTHETIC-KEY')
    expect(fetch).toHaveBeenCalledTimes(1)
    const [url, options] = fetch.mock.calls[0]
    expect(url.origin + url.pathname).toBe('https://api.regulations.gov/v4/documents')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      'filter[searchTerm]': 'wild rivers',
      'filter[documentType]': 'Proposed Rule,Rule,Notice',
      'page[size]': '25',
    })
    expect(url.href).not.toContain('SYNTHETIC-KEY')
    expect(options).toMatchObject({
      headers: { 'X-Api-Key': 'SYNTHETIC-KEY' },
      credentials: 'omit',
      redirect: 'error',
    })
  })
})

const props = (term: string, submitted?: { term: string }) => ({
  term,
  submitted,
  apiKey: 'DEMO_KEY',
  personalKey: false,
  open: vi.fn(),
  load: vi.fn(),
  onconnect: vi.fn(),
})

// The static files are absent here, and only the API request varies.
const api = (respond: (signal: AbortSignal) => Promise<Response>) =>
  vi.fn((url: URL, options: RequestInit) =>
    String(url).startsWith('https://api.')
      ? respond(options.signal!)
      : Promise.resolve(new Response('', { status: 404 })),
  )

describe('topic search states', () => {
  test.each([
    ['limit', () => Promise.resolve(new Response('', { status: 429 })), /limit for searching without a key/],
    ['failure', () => Promise.reject(new TypeError('offline')), /could not be searched/],
    ['empty', () => Promise.resolve(Response.json({ data: [] })), /No results/],
  ])('announces %s', async (name, respond, expected) => {
    vi.stubGlobal('fetch', api(respond))
    render(TopicSearch, props(`synthetic ${name}`, { term: `synthetic ${name}` }))
    expect(await screen.findByText(expected)).toBeTruthy()
    expect(screen.getByRole('status').textContent).toMatch(expected)
  })

  test.each([401, 403])('says the key was not accepted after HTTP %i', async (status) => {
    vi.stubGlobal(
      'fetch',
      api(() => Promise.resolve(new Response('', { status }))),
    )
    const values = props(`synthetic ${status}`, { term: `synthetic ${status}` })
    render(TopicSearch, values)
    expect(await screen.findByText('Regulations.gov did not accept the API key.')).toBeTruthy()
    expect(screen.queryByText(/connection/)).toBeNull()
    expect(screen.getByRole('link', { name: 'Search on Regulations.gov' })).toBeTruthy()
    await fireEvent.click(screen.getByRole('button', { name: 'Use your own API key' }))
    expect(values.onconnect).toHaveBeenCalled()
    expect(hasCachedSearch(`synthetic ${status}`)).toBe(false)
  })

  test('sends nothing while typing and aborts a superseded request', async () => {
    const signals: AbortSignal[] = []
    const fetch = api((signal) => {
      signals.push(signal)
      return new Promise(() => {})
    })
    vi.stubGlobal('fetch', fetch)
    const view = render(TopicSearch, props('wetlands'))
    await view.rerender(props('wetlands rule'))
    expect(signals).toHaveLength(0)
    await view.rerender(props('wetlands rule', { term: 'wetlands rule' }))
    await view.rerender(props('wetlands rules', { term: 'wetlands rules' }))
    expect(signals).toHaveLength(2)
    expect(signals[0].aborted).toBe(true)
    view.unmount()
    expect(signals[1].aborted).toBe(true)
  })
})
