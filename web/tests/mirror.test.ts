import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { adapter, collectionDataset } from '../src/adapter'
import type { AdapterEvent, Collection, MirrorProgress } from '../src/contracts'
import { sampleKind } from '../src/coverage'
import { encodeExport, parseImport } from '../src/files'
import {
  archiveChanged,
  clearListings,
  emptyProgress,
  fileUrl,
  listComments,
  lookupMirror,
  mirrorConfig,
  parseListing,
  readComments,
  readingOrder,
  selectCopy,
  unreadableCount,
  withoutLoaded,
} from '../src/mirror'
import { readCollectionSpec, sameCollection, writeCollectionSpec } from '../src/navigation'
import type { RawRow } from '../src/storage'

type File = { key: string; lastModified: string; etag: string; body: string }
const fixture: {
  docket: string
  title: string
  documents: Record<string, string>
  files: File[]
  expected: {
    readingOrder: string[]
    docketIds: string[]
    documentIds: Record<string, string[]>
    withdrawnIds: string[]
    unreadableIds: string[]
    markedUnavailableIds: string[]
    text: Record<string, string>
    since: { date: string; excludedIds: string[]; skippableWithoutReading: string[] }
  }
} = JSON.parse(readFileSync(resolve('../tests/fixtures/mirror_archive.json'), 'utf8'))

const escapeXml = (value: string) =>
  value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;')

function listingXml(files: File[], next?: string) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>mirrulations</Name><IsTruncated>${!!next}</IsTruncated>${
    next ? `<NextContinuationToken>${escapeXml(next)}</NextContinuationToken>` : ''
  }${files
    .map(
      (file) =>
        `<Contents><Key>${escapeXml(file.key)}</Key><LastModified>${file.lastModified}</LastModified><ETag>&quot;${file.etag}&quot;</ETag><Size>${file.body.length}</Size></Contents>`,
    )
    .join('')}</ListBucketResult>`
}

/** An in-memory bucket. `fail` may answer a request before the bucket does. */
function bucket(
  files: File[],
  {
    pageSize = 1000,
    delay = 0,
    fail,
  }: {
    pageSize?: number
    delay?: number
    fail?: (name: string, attempt: number) => Response | Error | undefined
  } = {},
) {
  const requests: string[] = []
  const attempts = new Map<string, number>()
  const stats = { active: 0, peak: 0, aborted: 0 }
  const fetch = async (input: string, init?: RequestInit) => {
    expect(init).toMatchObject({ credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer' })
    const url = new URL(input)
    expect(url.origin).toBe('https://mirrulations.s3.amazonaws.com')
    const listing = url.searchParams.get('list-type') === '2'
    const name = listing
      ? 'list:' + url.searchParams.get('prefix')
      : decodeURIComponent(url.pathname.slice(1))
    requests.push(name)
    const attempt = (attempts.get(name) ?? 0) + 1
    attempts.set(name, attempt)
    stats.active++
    stats.peak = Math.max(stats.peak, stats.active)
    try {
      await new Promise<void>((done, reject) => {
        const timer = setTimeout(done, delay)
        init?.signal?.addEventListener('abort', () => {
          clearTimeout(timer)
          stats.aborted++
          reject(new DOMException('Aborted', 'AbortError'))
        })
      })
      const failure = fail?.(name, attempt)
      if (failure instanceof Error) throw failure
      if (failure) return failure
      if (listing) {
        const prefix = url.searchParams.get('prefix')!
        const matches = files
          .filter((file) => file.key.startsWith(prefix))
          .sort((a, b) => (a.key < b.key ? -1 : 1))
        const start = Number(url.searchParams.get('continuation-token') ?? 0)
        const end = start + pageSize
        return new Response(
          listingXml(matches.slice(start, end), end < matches.length ? String(end) : undefined),
        )
      }
      const file = files.find((item) => item.key === name)
      return file ? new Response(file.body) : new Response('', { status: 404 })
    } finally {
      stats.active--
    }
  }
  vi.stubGlobal('fetch', vi.fn(fetch))
  const reads = () => requests.filter((name) => name.includes('/comments/') && !name.startsWith('list:'))
  return { requests, stats, reads }
}

const commentId = (name: string) => /comments\/([^/()]+)(?:\(\d+\))?\.json$/.exec(name)?.[1]

function collection(overrides: Partial<Collection> = {}, docket = fixture.docket): Collection {
  return {
    id: 'mirror-test',
    source: {
      id: docket,
      docket,
      kind: 'docket',
      title: fixture.title,
      url: `https://www.regulations.gov/docket/${docket}`,
    },
    scope: 'docket',
    limit: 100,
    since: '',
    persist: false,
    via: 'mirror',
    ...overrides,
  }
}

const documentCollection = (id: string) =>
  collection({
    scope: 'document',
    source: {
      id,
      docket: fixture.docket,
      kind: 'document',
      title: fixture.documents[id],
      url: `https://www.regulations.gov/document/${id}`,
    },
  })

async function load(
  request: Collection,
  {
    saved = new Map<string, RawRow>(),
    signal = new AbortController().signal,
    progress,
    resume = false,
    onEvent,
  }: {
    saved?: Map<string, RawRow>
    signal?: AbortSignal
    progress?: MirrorProgress
    resume?: boolean
    onEvent?: (event: AdapterEvent) => void
  } = {},
) {
  const events: AdapterEvent[] = []
  const result = await adapter.collectMirror(
    request,
    saved,
    signal,
    (event) => {
      events.push(event)
      onEvent?.(event)
    },
    { progress, resume },
  )
  return { ...result, saved, events }
}

/** Many synthetic comments in one docket. */
function synthetic(count: number, docket = 'SYN-2025-0100'): File[] {
  return Array.from({ length: count }, (_, index) => {
    const id = `${docket}-${String(index + 1).padStart(4, '0')}`
    return {
      key: `raw-data/${docket.split(/[-_]/)[0]}/${docket}/text-${docket}/comments/${id}.json`,
      lastModified: '2025-03-06T00:00:00.000Z',
      etag: id,
      body: JSON.stringify({
        data: {
          id,
          type: 'comments',
          attributes: { comment: `Text ${index}`, postedDate: '2025-03-03T05:00:00Z' },
        },
      }),
    }
  })
}

beforeEach(() => {
  mirrorConfig.retryDelay = 1
  clearListings()
})
afterEach(() => {
  vi.unstubAllGlobals()
  Object.assign(mirrorConfig, { retryDelay: 500, concurrency: 32 })
})

describe('the shared archive fixture', () => {
  test('orders IDs by digest', async () => {
    const order = await readingOrder([...fixture.expected.readingOrder].reverse())
    expect(order.map((entry) => entry.id)).toEqual(fixture.expected.readingOrder)
  })

  test('loads the docket in sample order', async () => {
    bucket(fixture.files, { pageSize: 3 })
    const result = await load(collection())
    expect([...result.saved.keys()]).toEqual(fixture.expected.docketIds)
    expect(result.complete).toBe(true)
    expect(result.mirror).toMatchObject({
      archived: fixture.expected.readingOrder.length,
      checked: fixture.expected.readingOrder.length,
      withdrawn: fixture.expected.withdrawnIds.length,
      damaged: fixture.expected.unreadableIds,
      retry: [],
      updated: '2025-03-11',
    })
    for (const [id, text] of Object.entries(fixture.expected.text))
      expect(result.saved.get(id)!.comment).toBe(text)
    expect(result.issue).toBe('2 comments could not be read from the archive.')
    // Eight comments, one withdrawn, one broken, and the extra copies that differ.
    expect(result.mirror.files).toBe(16)
  })

  test('a comment loaded from elsewhere no longer counts as unreadable, even after loading more', async () => {
    bucket(fixture.files)
    const { markedUnavailableIds, unreadableIds } = fixture.expected
    const first = await load(collection())
    const recovered = [markedUnavailableIds[0], unreadableIds[0]]
    for (const id of recovered) first.saved.set(id, { commentId: id })
    const progress = withoutLoaded(first.mirror, first.saved)
    expect(unreadableCount(progress)).toBe(first.missing - 2)
    const listed = { ...progress, unavailable: [] as string[] }
    await readComments({
      docket: fixture.docket,
      since: '',
      limit: 500,
      saved: first.saved,
      progress: listed,
      signal: new AbortController().signal,
      onRow: () => {},
      onProgress: () => {},
    })
    expect(unreadableCount(listed)).toBe(first.missing - 2)
  })

  test('counts marked comments as unavailable without fetching them', async () => {
    const server = bucket(fixture.files)
    const { markedUnavailableIds, readingOrder: ids } = fixture.expected
    const listing = await listComments(fixture.docket)
    expect(listing.unavailable).toEqual(markedUnavailableIds)
    expect(listing.groups.size).toBe(ids.length)
    for (const request of [collection(), documentCollection(Object.keys(fixture.documents)[0])]) {
      const result = await load(request)
      expect(result.mirror.unavailable).toEqual(markedUnavailableIds)
      expect(result.missing).toBe(markedUnavailableIds.length + fixture.expected.unreadableIds.length)
    }
    expect(server.requests.filter((name) => name.includes('_UNAVAILABLE'))).toEqual([])
  })

  test.each(Object.entries(fixture.expected.documentIds))('loads document %s', async (id, ids) => {
    bucket(fixture.files)
    const result = await load(documentCollection(id))
    expect([...result.saved.keys()]).toEqual(ids)
    for (const row of result.saved.values()) expect(row.commentOnDocumentId).toBe(id)
  })

  test('excludes comments posted before the date without reading those archived earlier', async () => {
    const server = bucket(fixture.files)
    const { date, excludedIds, skippableWithoutReading } = fixture.expected.since
    const result = await load(collection({ since: date }))
    expect([...result.saved.keys()]).toEqual(
      fixture.expected.docketIds.filter((id) => !excludedIds.includes(id)),
    )
    const read = new Set(server.reads().map(commentId))
    for (const id of skippableWithoutReading) expect(read.has(id)).toBe(false)
  })

  test('keeps the fields, attachment counts and links of API rows through export and import', async () => {
    bucket(fixture.files)
    const result = await load(collection())
    const id = 'SYN-2025-0009-0008'
    const row = result.saved.get(id)!
    expect(row.displayProperties).toBeUndefined()
    expect(row).toMatchObject({ commentId: id, docketId: fixture.docket, withdrawn: false })
    expect(JSON.parse(row.rawAttributes as string).displayProperties).toHaveLength(1)
    expect(row.attachmentLinks).toBe('https://downloads.regulations.gov/SYN-2025-0009-0008/attachment_1.pdf')
    const dataset = collectionDataset(
      collection(),
      [...result.saved.values()],
      false,
      undefined,
      result.mirror,
    )
    const record = dataset.records.find((item) => item.id === id)!
    expect(record).toMatchObject({ attachmentCount: 1, text: 'See attached — café “letter”.' })
    expect(record.attachmentLinks).toHaveLength(1)
    const imported = parseImport('again.json', encodeExport(dataset.records, 'json'))
    expect(imported.records.map((item) => item.id)).toEqual(dataset.records.map((item) => item.id))
    expect(imported.records.find((item) => item.id === id)).toMatchObject({ attachmentCount: 1 })
  })

  test('says that the records came from the archive', async () => {
    bucket(fixture.files)
    const result = await load(collection({ limit: 3 }))
    const stage = result.events.filter((event) => event.type === 'stage').at(-1)!
    expect(stage.dataset.description).toContain('Mirrulations archive')
    expect(stage.dataset.description).toContain('Archive last updated 2025-03-11')
    expect(stage.dataset.description).not.toContain('Regulations.gov public records')
    expect(stage.dataset.partial).toBe(true)
    expect(stage.dataset.provenance).toMatchObject({ via: 'mirror', randomSample: true })
    expect(sampleKind(stage.dataset)).toBe('random-sample')
    expect([...result.saved.keys()]).toEqual(fixture.expected.docketIds.slice(0, 3))
  })

  test('takes titles from the newest copy and does not match sibling records', async () => {
    const sibling = fixture.files
      .filter((file) => file.key.includes('/docket/'))
      .map((file) => ({ ...file, key: file.key.replaceAll(fixture.docket, fixture.docket + '1') }))
    bucket([...sibling, ...fixture.files])
    await expect(lookupMirror(collection().source)).resolves.toMatchObject({ title: fixture.title })
    for (const id of Object.keys(fixture.documents))
      await expect(lookupMirror(documentCollection(id).source)).resolves.toMatchObject({
        title: fixture.documents[id],
      })
    await expect(lookupMirror(collection({}, 'SYN-2025-000').source)).resolves.toBeUndefined()
  })
})

test('parses listings defensively and encodes file names', () => {
  expect(() => parseListing('<html></html>')).toThrow('unreadable file list')
  expect(() => parseListing('<ListBucketResult><Contents>')).toThrow('unreadable file list')
  expect(() => parseListing('<!DOCTYPE x [<!ENTITY a "b">]><ListBucketResult/>')).toThrow()
  expect(() => parseListing('<ListBucketResult><IsTruncated>true</IsTruncated></ListBucketResult>')).toThrow()
  expect(() =>
    parseListing(
      '<ListBucketResult><Contents><Key>a</Key></Contents><IsTruncated>false</IsTruncated></ListBucketResult>',
    ),
  ).toThrow()
  expect(fileUrl('raw-data/A/B(1) #?.json')).toBe(
    'https://mirrulations.s3.amazonaws.com/raw-data/A/B%281%29%20%23%3F.json',
  )
  expect(() => fileUrl('raw-data/../x')).toThrow()
})

test('breaks a modification tie in favour of the withdrawn copy', () => {
  const copy = (withdrawn: boolean, modifyDate = '2025-03-05T00:00:00Z') => ({
    resource: { id: 'x', attributes: { withdrawn, modifyDate } },
  })
  expect(selectCopy([copy(true), copy(false)]).resource.attributes.withdrawn).toBe(true)
  expect(selectCopy([copy(false), copy(true)]).resource.attributes.withdrawn).toBe(true)
  expect(selectCopy([copy(true), copy(false, '2025-03-06T00:00:00Z')]).resource.attributes.withdrawn).toBe(
    false,
  )
})

test('reads underscored IDs', async () => {
  bucket(synthetic(3, 'EPA_FRDOC_0001'))
  const result = await load(collection({}, 'EPA_FRDOC_0001'))
  expect(result.saved.size).toBe(3)
})

test('many markers do not stop loading', async () => {
  const files = synthetic(40)
  const marked = files
    .slice(1)
    .map((file) => ({ ...file, key: file.key.replace('.json', '_UNAVAILABLE(2)') }))
  bucket([files[0], ...marked])
  const result = await load(collection({}, 'SYN-2025-0100'))
  expect(result.complete).toBe(true)
  expect(result.saved.size).toBe(1)
  expect(result.mirror).toMatchObject({ archived: 1 })
  expect(result.mirror.unavailable).toHaveLength(39)
  expect(result.issue).toBe('39 comments could not be read from the archive.')
})

test('keeps requests within the concurrency bound', async () => {
  const server = bucket(synthetic(150), { delay: 2 })
  const result = await load(collection({ limit: 150 }, 'SYN-2025-0100'))
  expect(result.saved.size).toBe(150)
  expect(server.stats.peak).toBeGreaterThan(8)
  expect(server.stats.peak).toBeLessThanOrEqual(mirrorConfig.concurrency)
})

test('pauses promptly and resumes without reading saved or checked comments again', async () => {
  mirrorConfig.concurrency = 4
  const files = synthetic(40)
  const server = bucket(files, { delay: 60 })
  const run = new AbortController()
  const saved = new Map<string, RawRow>()
  const request = collection({ limit: 40 }, 'SYN-2025-0100')
  const first = await load(request, {
    saved,
    signal: run.signal,
    onEvent: (event) => {
      if (event.type === 'progress' && event.collected >= 8 && !run.signal.aborted) run.abort()
    },
  })
  expect(first.complete).toBe(false)
  expect(first.issue).toContain('Collection paused')
  expect(server.stats.aborted).toBeGreaterThan(0)
  expect(server.stats.active).toBe(0)
  expect(saved.size).toBeGreaterThanOrEqual(8)
  expect(saved.size).toBeLessThan(40)
  const kept = new Set(saved.keys())
  const before = server.requests.length
  const second = await load(request, { saved, progress: first.mirror, resume: true })
  expect(second.complete).toBe(true)
  expect(second.issue).toBeUndefined()
  expect(saved.size).toBe(40)
  expect(second.mirror.checked).toBe(40)
  for (const name of server.requests.slice(before)) expect(kept.has(commentId(name) ?? '')).toBe(false)
  const order = await readingOrder(files.map((file) => commentId(file.key)!))
  expect([...saved.keys()]).toEqual(order.map((entry) => entry.id))
})

test('retries passing errors, but not missing files', async () => {
  const files = synthetic(4)
  const server = bucket(files, {
    fail: (name, attempt) => {
      if (name.endsWith('0001.json') && attempt < 3) return new Response('SlowDown', { status: 503 })
      if (name.endsWith('0002.json') && attempt < 2) return new TypeError('offline')
      if (name.endsWith('0003.json')) return new Response('', { status: 404 })
    },
  })
  const result = await load(collection({}, 'SYN-2025-0100'))
  expect(result.saved.size).toBe(3)
  expect(result.mirror).toMatchObject({ damaged: ['SYN-2025-0100-0003'], retry: [] })
  expect(server.reads().filter((name) => name.endsWith('0001.json'))).toHaveLength(3)
  expect(server.reads().filter((name) => name.endsWith('0003.json'))).toHaveLength(1)
})

test('treats an ID with one unreadable copy as unavailable, and tries it again later', async () => {
  const files = synthetic(3)
  files.push({ ...files[0], key: files[0].key.replace('.json', '(1).json'), etag: 'second' })
  let broken = true
  bucket(files, {
    fail: (name) => (broken && name.endsWith('(1).json') ? new Response('', { status: 500 }) : undefined),
  })
  const request = collection({}, 'SYN-2025-0100')
  const first = await load(request)
  expect(first.saved.size).toBe(2)
  expect(first.mirror.retry).toEqual(['SYN-2025-0100-0001'])
  expect(first.missing).toBe(1)
  broken = false
  const second = await load(request, { saved: first.saved, progress: first.mirror, resume: true })
  expect(second.saved.size).toBe(3)
  expect(second.missing).toBe(0)
  const order = await readingOrder(second.saved.keys())
  expect([...second.saved.keys()]).toEqual(order.map((entry) => entry.id))
})

test('stops when many files fail and keeps progress for resume', async () => {
  const files = synthetic(100)
  let offline = false
  let served = 0
  bucket(files, {
    fail: (name) => {
      if (name.startsWith('list:')) return
      if (++served > 20) offline = true
      return offline ? new TypeError('offline') : undefined
    },
  })
  const request = collection({}, 'SYN-2025-0100')
  const first = await load(request)
  expect(first.complete).toBe(false)
  expect(first.issue).toContain('loading stopped')
  expect(first.saved.size).toBe(20)
  expect(first.mirror.checked).toBeLessThan(100)
  offline = false
  served = -1000
  const second = await load(request, { saved: first.saved, progress: first.mirror, resume: true })
  expect(second.complete).toBe(true)
  expect(second.saved.size).toBe(100)
})

test.each([
  ['a failed request', () => new Response('', { status: 500 })],
  ['malformed XML', () => new Response('<ListBucketResult>')],
])('reports %s while listing, and resumes', async (_, response) => {
  let broken = true
  bucket(synthetic(5), {
    fail: (name) => (broken && name.startsWith('list:') ? response() : undefined),
  })
  const request = collection({}, 'SYN-2025-0100')
  const first = await load(request)
  expect(first.complete).toBe(false)
  expect(first.issue).toMatch(/archive/)
  broken = false
  const second = await load(request, { progress: first.mirror, resume: true })
  expect(second.saved.size).toBe(5)
})

test('publishes a growing collection a bounded number of times', async () => {
  const result = await (async () => {
    bucket(synthetic(400))
    return load(collection({ limit: 400 }, 'SYN-2025-0100'))
  })()
  const stages = result.events.filter((event) => event.type === 'stage')
  expect(stages.length).toBeLessThan(15)
  expect(stages.at(-1)!.dataset.records).toHaveLength(400)
})

test('keeps collections and links without a source on the official API', () => {
  const params = new URLSearchParams('data=live&source=SYN-2025-0009&scope=docket&limit=5')
  const old = readCollectionSpec(params)!
  expect(old.via).toBeUndefined()
  expect(sameCollection(old, { ...old, via: 'api' })).toBe(true)
  expect(sameCollection(old, { ...old, via: 'mirror' })).toBe(false)
  expect(writeCollectionSpec(new URLSearchParams(), old).has('via')).toBe(false)
  const mirrored = writeCollectionSpec(new URLSearchParams(), { ...old, via: 'mirror' })
  expect(readCollectionSpec(mirrored)?.via).toBe('mirror')
  mirrored.set('via', 'elsewhere')
  expect(readCollectionSpec(mirrored)).toBeUndefined()
  const saved = collection()
  delete saved.via
  const dataset = collectionDataset(saved, [{ commentId: 'SYN-2025-0009-0001' }], false, 1)
  expect(dataset.description).toContain('Regulations.gov public records')
  expect(dataset.provenance).not.toHaveProperty('via')
})

test('the collection takes the source title, and old saves without one show the ID', () => {
  const saved = collection()
  const { source } = saved
  const titled = (changes: object, scope: 'docket' | 'document' = 'docket') =>
    collectionDataset({ ...saved, scope, source: { ...source, ...changes } }, [], false).title
  const document = { kind: 'document', id: `${source.docket}-0001` } as const

  expect(titled({ title: 'Fictional title' })).toBe('Fictional title')
  // A whole docket loaded from a document's page takes the document's title.
  expect(titled({ ...document, title: 'Fictional title' })).toBe('Fictional title')
  expect(titled({ ...document, title: 'Fictional title' }, 'document')).toBe('Fictional title')
  expect(titled({ ...document, title: document.id })).toBe(source.docket)
  expect(titled({ ...document, title: document.id }, 'document')).toBe(document.id)
  expect(titled({ ...document, title: undefined })).toBe(source.docket)
})

describe('changes to the archive', () => {
  const docket = 'SYN-2025-0100'
  const later = (file: File) => ({ ...file, lastModified: '2025-04-01T00:00:00.000Z' })

  async function changed(progress: MirrorProgress, files: File[]) {
    clearListings()
    bucket(files)
    return archiveChanged(docket, progress, '2025-03-10T00:00:00Z')
  }

  test('notices new comments, new copies and markers, but not the same bytes uploaded again', async () => {
    const files = synthetic(20)
    bucket(files)
    const { mirror } = await load(collection({}, docket))
    expect(mirror.fingerprint).toMatch(/^[0-9a-f]{64}$/)

    expect(await changed(mirror, files)).toBe(false)
    expect(await changed(mirror, files.map(later))).toBe(false)
    expect(await changed(mirror, synthetic(21))).toBe(true)
    expect(await changed(mirror, files.slice(1))).toBe(true)
    const copy = { ...files[0], key: files[0].key.replace('.json', '(1).json'), etag: 'edited' }
    expect(await changed(mirror, [...files, copy])).toBe(true)
    const marker = { ...files[0], key: files[0].key.replace('.json', '_UNAVAILABLE'), etag: 'marker' }
    expect(await changed(mirror, [...files, marker])).toBe(true)
  })

  test('compares a collection saved without a fingerprint by time', async () => {
    const files = synthetic(5)
    const old = emptyProgress()
    expect(await changed(old, files)).toBe(false)
    expect(await changed(old, [later(files[0]), ...files.slice(1)])).toBe(true)
  })

  /** A run that stopped partway, here at a smaller limit. */
  async function stoppedAfter(count: number, request: Collection, files: File[]) {
    bucket(files)
    const saved = new Map<string, RawRow>()
    const first = await load({ ...request, limit: count }, { saved })
    return { saved, progress: first.mirror }
  }

  /** An ID whose digest sorts before the given one. */
  async function earlierId(digest: string) {
    for (let n = 1000; ; n++) {
      const id = `${docket}-${n}`
      if ((await readingOrder([id]))[0].digest < digest) return id
    }
  }

  test.each([true, false])(
    'reads a comment added before the saved position (fingerprint saved: %s)',
    async (fingerprint) => {
      const files = synthetic(30)
      const request = collection({ startedAt: '2025-03-10T00:00:00Z' }, docket)
      const { saved, progress } = await stoppedAfter(10, request, files)
      if (!fingerprint) {
        delete progress.fingerprint
        delete progress.seen
      }
      const id = await earlierId(progress.after)
      const [template] = synthetic(1)
      const added = later({
        ...template,
        key: template.key.replace(`${docket}-0001.json`, `${id}.json`),
        etag: id,
        body: template.body.replace(`${docket}-0001`, id),
      })
      clearListings()
      const { reads } = bucket([...files, added])
      const result = await load(request, { saved, progress, resume: true })

      expect(result.saved.size).toBe(31)
      expect(result.mirror).toMatchObject({ checked: 31, archived: 31 })
      const order = (await readingOrder(result.saved.keys())).map((entry) => entry.id)
      expect([...result.saved.keys()]).toEqual(order)
      // Loaded comments are not read again.
      expect(reads()).toHaveLength(21)
    },
  )

  test('loading more gives the same comments as one bigger load', async () => {
    const files = synthetic(60)
    bucket(files)
    const whole = await load(collection({ limit: 45 }, docket))
    clearListings()
    const { reads } = bucket(files)
    const first = await load(collection({ limit: 20 }, docket))
    const before = reads().length
    const loaded = new Set(first.saved.keys())
    const more = await load(collection({ limit: 45 }, docket), {
      saved: first.saved,
      progress: first.mirror,
      resume: true,
    })
    expect([...more.saved.keys()]).toEqual([...whole.saved.keys()])
    // Only the added comments are fetched, apart from reads already in flight at the first limit.
    expect(
      reads()
        .slice(before)
        .map(commentId)
        .filter((id) => loaded.has(id!)),
    ).toEqual([])
  })

  test('a load that read every comment is not partial, even with unreadable ones', async () => {
    const files = synthetic(5)
    files[0] = { ...files[0], body: 'not json' }
    bucket(files)
    const request = collection({}, docket)
    const result = await load(request)
    const dataset = collectionDataset(request, [...result.saved.values()], false, undefined, result.mirror)
    expect(dataset.partial).toBe(false)
    expect(result.issue).toBe('1 comment could not be read from the archive.')
    const published = result.events.filter((event) => event.type === 'stage').at(-1)!
    expect(published.dataset.partial).toBe(false)
  })

  test('describes a document sample as a sample of its comments', async () => {
    const [id] = Object.keys(fixture.documents)
    bucket(fixture.files)
    const result = await load({ ...documentCollection(id), limit: 1 })
    expect(result.issue).toContain("a random sample of this document's comments")
  })
})
