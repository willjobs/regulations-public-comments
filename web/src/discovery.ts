import { readSnapshot, snapshotFilename } from './snapshot'
import { documentPattern, official } from './references'

export const categories = {
  active: 'Recent activity',
  emerging: 'Emerging activity',
  repeated: 'Repeated wording',
  diverse: 'Theme variety',
}
export type Category = keyof typeof categories

export type Discussion = {
  id: string
  title: string
  agency: string
  url: string
  scope: 'document'
  total: number
  recent: number | null
  prior: number | null
  increase: number | null
  growth: number | null
  repeatShare: number | null
  repeated?: number
  analyzable?: number
  withAttachmentText?: number
  distinct?: number
  assigned?: number
  topicCount?: number
  analyzedAt?: string
  topicAnalyzedAt?: string
}

export type Featured = {
  id: string
  document: string
  title: string
  agency: string
  date: string
  records: number
  sourceTotal?: number
  insight: string
  sha256: string
  /** A static page for link previews, relative to the site root. */
  page?: string
}

type Feed = {
  generatedAt: string
  endExclusive: string
  candidateCount: number
  categories: Record<Category, Discussion[]>
}

const validDate = (value: string) => typeof value === 'string' && Number.isFinite(Date.parse(value))
const count = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const nonempty = (value: unknown) => typeof value === 'string' && value.trim().length > 0

async function readJson(filename: string, signal?: AbortSignal) {
  const response = await fetch(new URL(filename, document.baseURI), { signal })
  if (response.status === 404 || response.headers.get('content-type')?.includes('text/html')) return undefined
  if (!response.ok) throw new Error('Public data unavailable')
  return response.json()
}

export async function loadDiscovery(signal: AbortSignal): Promise<Feed | undefined> {
  const value = await readJson('discovery.json', signal)
  if (value === undefined) return
  if (
    value?.schemaVersion !== 1 ||
    !validDate(value.generatedAt) ||
    !validDate(value.endExclusive) ||
    !count(value.candidateCount)
  )
    throw new Error('Invalid discovery feed')
  for (const key of Object.keys(categories) as Category[]) {
    const rows = value.categories?.[key]
    if (
      !Array.isArray(rows) ||
      rows.length > 5 ||
      rows.some(
        (row) =>
          !row ||
          !documentPattern.test(row.id) ||
          !nonempty(row.title) ||
          !nonempty(row.agency) ||
          row.scope !== 'document' ||
          row.url !== `${official}/document/${row.id}` ||
          !count(row.total) ||
          (key === 'active' && !count(row.recent)) ||
          (key === 'emerging' &&
            (!count(row.recent) ||
              !count(row.increase) ||
              !count(row.prior) ||
              (row.growth !== null && !Number.isFinite(row.growth)))) ||
          (key === 'repeated' &&
            (!count(row.repeated) ||
              !count(row.analyzable) ||
              !Number.isFinite(row.repeatShare) ||
              row.repeatShare <= 0 ||
              row.repeatShare > 1 ||
              !validDate(row.analyzedAt))) ||
          (key === 'diverse' &&
            (!count(row.distinct) ||
              !count(row.topicCount) ||
              !count(row.assigned) ||
              !validDate(row.analyzedAt))),
      )
    )
      throw new Error('Invalid discovery category')
  }
  return value
}

// Matches MAX_FEATURED in scripts/automatic_featured.py.
const maxFeatured = 12

export async function loadFeatured(signal?: AbortSignal): Promise<Featured[]> {
  const value = await readJson('featured.json', signal)
  if (value === undefined) return []
  if (
    value?.schemaVersion !== 1 ||
    !Array.isArray(value.datasets) ||
    value.datasets.length > maxFeatured ||
    value.datasets.some(
      (row: Featured) =>
        !row ||
        !/^[a-z0-9-]{1,64}$/.test(row.id) ||
        !documentPattern.test(row.document) ||
        !nonempty(row.title) ||
        !nonempty(row.agency) ||
        !validDate(row.date) ||
        !count(row.records) ||
        (row.sourceTotal !== undefined && (!count(row.sourceTotal) || row.sourceTotal < row.records)) ||
        !nonempty(row.insight) ||
        !/^[0-9a-f]{64}$/.test(row.sha256) ||
        (row.page !== undefined && row.page !== `analyses/${row.id}/`),
    ) ||
    new Set(value.datasets.map((row: Featured) => row.id)).size !== value.datasets.length
  )
    throw new Error('Invalid featured analyses')
  return value.datasets
}

export async function loadPublishedSnapshot(item?: Featured, signal?: AbortSignal) {
  const filename = item ? `featured/${item.id}-${item.sha256}.json` : snapshotFilename
  const response = await fetch(new URL(filename, document.baseURI), { signal })
  if (!response.ok) throw new Error('Snapshot unavailable')
  const bytes = await response.arrayBuffer()
  if (item) {
    const digest = await crypto.subtle.digest('SHA-256', bytes)
    const checksum = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
    if (checksum !== item.sha256) throw new Error('Snapshot checksum mismatch')
  }
  const loaded = readSnapshot(JSON.parse(new TextDecoder().decode(bytes)))
  if (
    item &&
    (loaded.source !== `${official}/document/${item.document}` ||
      loaded.snapshot !== item.date ||
      loaded.records.length !== item.records ||
      (item.sourceTotal !== undefined && loaded.provenance?.sourceTotal !== item.sourceTotal) ||
      loaded.title !== item.title)
  )
    throw new Error('Invalid featured snapshot metadata')
  return loaded
}

/** The rows worth showing: quiet recent-activity rows drop out unless that would empty the list. */
export function visibleRows(categoryRows: Record<Category, Discussion[]>) {
  const busy = categoryRows.active.filter((row) => (row.recent ?? 0) >= 10)
  return busy.length ? { ...categoryRows, active: busy } : categoryRows
}

export function discussionMetric(category: Category, row: Discussion): string {
  switch (category) {
    case 'active':
      return `${row.recent?.toLocaleString()} comments posted in seven days`
    case 'emerging':
      return `${row.recent?.toLocaleString()} comments posted, up ${row.increase?.toLocaleString()}${
        row.prior ? ` (${Math.round((row.growth ?? 0) * 100)}%)` : ' · New activity'
      }`
    case 'repeated':
      return `${Math.round((row.repeatShare ?? 0) * 100)}% repeated wording · ${row.repeated?.toLocaleString()} of ${row.analyzable?.toLocaleString()} ${row.withAttachmentText ? 'records with usable text' : 'inline-text records'}`
    case 'diverse':
      return `${row.distinct?.toLocaleString()} distinct messages · ${row.assigned?.toLocaleString()} assigned across ${row.topicCount} themes`
  }
}
