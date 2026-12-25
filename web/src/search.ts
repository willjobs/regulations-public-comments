import { easternDay } from './docket'
import type { Discussion, Featured } from './discovery'
import { docketPattern, documentPattern, official } from './references'

export const searchPageSize = 25
const maxTermLength = 200

/** Text the app should open directly rather than search for: a URL or something shaped like an ID. */
export function isReference(input: string) {
  const text = input.trim()
  return (
    /https?:\/\/|\bwww\.|regulations\.gov\//i.test(text) ||
    docketPattern.test(text) ||
    documentPattern.test(text) ||
    /^\S*[-_](?:19|20)\d{2}[-_]\S*$/.test(text)
  )
}

export const normalizeTerm = (term: string) =>
  term.trim().replace(/\s+/g, ' ').toLowerCase().slice(0, maxTermLength)

export const officialSearch = (term: string) =>
  `${official}/search?filter=${encodeURIComponent(normalizeTerm(term))}`

export const docketOf = (documentId: string) => documentId.replace(/-\d+$/, '')

/** Published analyses, then discovery rows, whose title, agency or ID contain every word. */
export function localMatches(term: string, featured: Featured[], rows: Discussion[]) {
  const words = normalizeTerm(term).split(' ').filter(Boolean)
  const matches = (...fields: string[]) => {
    const text = fields.join(' ').toLowerCase()
    return words.length > 0 && words.every((word) => text.includes(word))
  }
  const analyses = featured.filter((item) => matches(item.title, item.agency, item.document))
  const seen = new Set(featured.map((item) => item.document))
  const others: Discussion[] = []
  for (const row of rows) {
    if (seen.has(row.id) || !matches(row.title, row.agency, row.id)) continue
    seen.add(row.id)
    others.push(row)
  }
  return { analyses, others }
}

export type DocumentResult = {
  id: string
  docket: string
  title: string
  agency: string
  type: string
  posted?: string
  commentEnd?: string
}

const rank: Record<string, number> = { 'Proposed Rule': 0, Notice: 1, Rule: 2 }
const safeId = /^[A-Za-z0-9_.-]{1,100}$/
const label = (value: unknown, limit: number) =>
  typeof value === 'string' ? value.trim().slice(0, limit) : ''

export function readDocuments(value: unknown): DocumentResult[] {
  const data = (value as { data?: unknown } | null)?.data
  if (!Array.isArray(data) || data.length > searchPageSize) throw new Error('Unexpected search response')
  return data.flatMap((row) => {
    const attributes = row?.attributes
    const title = label(attributes?.title, 500)
    const type = label(attributes?.documentType, 40)
    if (typeof row?.id !== 'string' || !safeId.test(row.id) || !title || !(type in rank)) return []
    const docket = label(attributes.docketId, 100)
    return [
      {
        id: row.id,
        docket: safeId.test(docket) ? docket : docketOf(row.id),
        title,
        agency: label(attributes.agencyId, 40),
        type,
        posted: easternDay(attributes.postedDate),
        commentEnd: easternDay(attributes.commentEndDate),
      },
    ]
  })
}

/**
 * One document per docket, preferring an analysed one, then a proposed rule, a notice and a rule.
 * Dockets keep the API's relevance order, with analysed dockets first.
 */
export function onePerDocket(results: DocumentResult[], featured: Featured[]) {
  const analysed = new Set(featured.map((item) => item.document))
  const analysedDockets = new Set(featured.map((item) => docketOf(item.document)))
  const score = (item: DocumentResult) => (analysed.has(item.id) ? -1 : rank[item.type])
  const dockets = new Map<string, DocumentResult>()
  for (const item of results) {
    const best = dockets.get(item.docket)
    if (!best || score(item) < score(best)) dockets.set(item.docket, item)
  }
  return [...dockets.values()].sort(
    (a, b) => Number(analysedDockets.has(b.docket)) - Number(analysedDockets.has(a.docket)),
  )
}

export class SearchLimitError extends Error {}
export class SearchKeyError extends Error {}

const cache = new Map<string, DocumentResult[]>()

export const hasCachedSearch = (term: string) => cache.has(normalizeTerm(term))

/** One search request. Successful answers are kept for the rest of the visit. */
export async function searchDocuments(term: string, key: string, signal?: AbortSignal) {
  const query = normalizeTerm(term)
  const cached = cache.get(query)
  if (cached) return cached
  const url = new URL('https://api.regulations.gov/v4/documents')
  url.searchParams.set('filter[searchTerm]', query)
  url.searchParams.set('filter[documentType]', 'Proposed Rule,Rule,Notice')
  url.searchParams.set('page[size]', String(searchPageSize))
  const response = await fetch(url, {
    headers: { 'X-Api-Key': key },
    credentials: 'omit',
    redirect: 'error',
    signal,
  })
  if (response.status === 429) throw new SearchLimitError('Search limit reached')
  if (response.status === 401 || response.status === 403) throw new SearchKeyError('API key not accepted')
  if (!response.ok) throw new Error('Search unavailable')
  const results = readDocuments(await response.json())
  cache.set(query, results)
  return results
}
