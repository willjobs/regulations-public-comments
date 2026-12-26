import type { BrowserContext } from '@playwright/test'
import { createHash } from 'node:crypto'

export const docket = 'EPA-HQ-2025-0009'
export const documentA = `${docket}-0900`
export const documentB = `${docket}-0901`
export const id = (n: number) => `${docket}-${String(n).padStart(4, '0')}`
export const day = '2025-03-03T05:00:00Z'

const prefix = `raw-data/EPA/${docket}/text-${docket}/`
const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Api-Key' }
export const digest = (value: string) => createHash('sha256').update(value).digest('hex')

const documentResource = (name: string, object: string) => ({
  id: name,
  type: 'documents',
  attributes: {
    docketId: docket,
    objectId: object,
    title: `Fictional rule ${object}`,
    lastModifiedDate: day,
  },
})

/** Comments 1 to 30 are on the first document and the rest on the second. */
export function comment(n: number, text = `Please monitor water quality at fictional site ${n}.`) {
  const on = n > 30 && n <= 40 ? [documentB, 'obj-b'] : [documentA, 'obj-a']
  return {
    id: id(n),
    type: 'comments',
    attributes: {
      docketId: docket,
      commentOnDocumentId: on[0],
      commentOn: on[1],
      title: `Fictional comment ${n}`,
      comment: text,
      postedDate: day,
      modifyDate: day,
      withdrawn: false,
    },
  }
}

/**
 * A synthetic Mirrulations bucket for one docket. The last of the first comments is withdrawn.
 * `holdAfter` holds comment reads past a number until `release` is called.
 */
export async function archive(context: BrowserContext, { count = 40, unavailable = [] as number[] } = {}) {
  const files = new Map<string, { body: object; modified: string }>()
  const put = (key: string, body: object, modified = '2025-03-06T00:00:00.000Z') =>
    files.set(prefix + key, { body, modified })
  put(`docket/${docket}.json`, {
    data: { id: docket, type: 'dockets', attributes: { title: 'Fictional archive docket' } },
  })
  put(`documents/${documentA}.json`, { data: documentResource(documentA, 'obj-a') })
  put(`documents/${documentB}.json`, { data: documentResource(documentB, 'obj-b') })
  for (let n = 1; n <= count; n++) {
    const data = comment(n)
    data.attributes.withdrawn = n === count
    put(`comments/${id(n)}.json`, { data })
  }
  // Comments that the archive marks as ones it failed to fetch.
  for (const n of unavailable) put(`comments/${id(n)}_UNAVAILABLE`, {})

  let allowed = Infinity
  let waiting: (() => void)[] = []
  const state = {
    reads: [] as string[],
    api: [] as string[],
    held: 0,
    add(n: number) {
      put(`comments/${id(n)}.json`, { data: comment(n) }, new Date().toISOString())
    },
    holdAfter(reads: number) {
      allowed = state.reads.length + reads
      state.held = 0
    },
    release() {
      allowed = Infinity
      for (const resume of waiting) resume()
      waiting = []
    },
  }
  context.on('request', (request) => {
    if (request.url().includes('api.regulations.gov')) state.api.push(request.url())
  })
  await context.route('https://mirrulations.s3.amazonaws.com/**', async (route) => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('list-type') === '2') {
      const wanted = url.searchParams.get('prefix')!
      const contents = [...files]
        .filter(([key]) => key.startsWith(wanted))
        .map(
          ([key, file]) =>
            `<Contents><Key>${key}</Key><LastModified>${file.modified}</LastModified><ETag>"${digest(JSON.stringify(file.body))}"</ETag><Size>100</Size></Contents>`,
        )
        .join('')
      return route.fulfill({
        headers: cors,
        contentType: 'application/xml',
        body: `<ListBucketResult><IsTruncated>false</IsTruncated>${contents}</ListBucketResult>`,
      })
    }
    const key = decodeURIComponent(url.pathname.slice(1))
    const file = files.get(key)
    if (key.includes('/comments/')) {
      state.reads.push(key)
      if (state.reads.length > allowed) {
        state.held++
        await new Promise<void>((resolve) => waiting.push(resolve))
      }
    }
    // A paused load abandons its requests, so answering them can fail.
    await route
      .fulfill(file ? { headers: cors, json: file.body } : { headers: cors, status: 404, body: '' })
      .catch(() => {})
  })
  return state
}

/** The official API for the same docket, listing the given comments. */
export async function officialApi(
  context: BrowserContext,
  comments: ReturnType<typeof comment>[],
  { modified = {} as Record<string, string>, extraDocuments = 0 } = {},
) {
  const state = { details: [] as string[], requests: 0, commentLists: 0, failDetailAt: 0 }
  // Supporting documents without comments, which still cost a request each to list.
  const documents = [
    documentResource(documentA, 'obj-a'),
    documentResource(documentB, 'obj-b'),
    ...Array.from({ length: extraDocuments }, (_, n) =>
      documentResource(`${docket}-${String(910 + n).padStart(4, '0')}`, `extra-${n}`),
    ),
  ]
  const page = (data: object[]) => ({
    data,
    meta: { totalElements: data.length, lastPage: true, pageNumber: 1 },
  })
  await context.route('https://api.regulations.gov/**', (route) => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors })
    state.requests++
    const url = new URL(route.request().url())
    const json = (body: object) => route.fulfill({ headers: cors, json: body })
    // The document that the package requests to test a key.
    if (url.pathname === '/v4/documents/FDA-2009-N-0501-0012') return json({ data: {} })
    if (url.pathname === '/v4/documents') return json(page(documents))
    if (url.pathname === '/v4/comments') {
      state.commentLists++
      const object = url.searchParams.get('filter[commentOnId]')
      return json(
        page(
          comments
            .filter((entry) => entry.attributes.commentOn === object)
            .map((entry) => ({
              id: entry.id,
              type: 'comments',
              attributes: {
                lastModifiedDate: modified[entry.id] ?? day,
                postedDate: entry.attributes.postedDate,
                withdrawn: entry.attributes.withdrawn,
              },
            })),
        ),
      )
    }
    const name = url.pathname.split('/').at(-1)!
    const found = comments.find((entry) => entry.id === name)
    if (!found) return route.fulfill({ status: 404, headers: cors, json: {} })
    if (state.details.length + 1 === state.failDetailAt) {
      state.failDetailAt = 0
      return route.fulfill({ status: 429, headers: cors, json: {} })
    }
    state.details.push(name)
    return json({
      data: {
        ...found,
        attributes: { ...found.attributes, modifyDate: modified[name] ?? day },
      },
    })
  })
  return state
}
