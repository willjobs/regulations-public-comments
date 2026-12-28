import { formatDay } from './docket'
import { normalizeRow } from './files'
import { readingOrder } from './mirror'
import type { OfficialCheck } from './contracts'
import type { RawRow } from './storage'

/** A comment as the official API lists it, without its details. */
export interface Header {
  id: string
  modified: string | null
  posted: string | null
  withdrawn: boolean
  relationships: Record<string, string>
}

export interface Plan {
  /** Comments to fetch that the collection lacks. */
  missing: Header[]
  /** Comments to fetch again because the API changed them after our copy. */
  changed: Header[]
  removed: string[]
  withdrawn: string[]
  /** Loaded comments on documents with nothing listed, which cannot be compared. */
  unchecked: number
}

/**
 * The part of a random sample already read, as the digest of the last comment in it.
 * Omit it for a collection that read every comment.
 */
export type Stretch = string | undefined

const postedOn = (header: Header) =>
  normalizeRow({ commentId: header.id, postedDate: header.posted ?? undefined }).posted

export const postedSince = (posted: string | undefined, since: string) =>
  !since || (!!posted && posted >= since)

/** Whether the API's modification time is later than the one in our copy. */
export function modifiedLater(header: Header, row: RawRow) {
  const official = Date.parse(header.modified ?? '')
  if (!Number.isFinite(official)) return false
  const ours = Date.parse(typeof row.modifyDate === 'string' ? row.modifyDate : '')
  return !Number.isFinite(ours) || official > ours
}

/** The hourly limit of a standard API key. */
export const requestsPerHour = 1000

/** Removals above this number, or this share of the collection, need the visitor's agreement. */
export const manyRemovals = (removals: number, loaded: number) => removals > Math.max(5, loaded * 0.02)

/** Keep comments that are no longer listed, as ones the check could not confirm either way. */
export const keepUnlisted = (plan: Plan): Plan => ({
  ...plan,
  removed: [],
  unchecked: plan.unchecked + plan.removed.length,
})

export function describeCheck(check: OfficialCheck, day = (on: string) => formatDay(on, 'short')) {
  if (check.beforeMore)
    return `Some comments were checked against Regulations.gov on ${day(check.on)}, before more were loaded.`
  const result = [
    `${check.added.toLocaleString()} ${check.added === 1 ? 'comment' : 'comments'} added, ${check.updated.toLocaleString()} updated`,
    check.removed ? `${check.removed.toLocaleString()} no longer listed by Regulations.gov and removed` : '',
    check.withdrawn ? `${check.withdrawn.toLocaleString()} withdrawn and removed` : '',
    check.unchecked ? `${check.unchecked.toLocaleString()} could not be checked and were kept as loaded` : '',
  ]
  return `Checked against Regulations.gov on ${day(check.on)}: ${result.filter(Boolean).join('; ')}.`
}

/** Compare a collection with a complete header listing. */
export async function planCheck(
  headers: ReadonlyMap<string, Header>,
  saved: ReadonlyMap<string, RawRow>,
  { since, stretch }: { since: string; stretch: Stretch },
): Promise<Plan> {
  const plan: Plan = { missing: [], changed: [], removed: [], withdrawn: [], unchecked: 0 }
  const added: Header[] = []
  for (const header of headers.values()) {
    const row = saved.get(header.id)
    if (row) {
      if (header.withdrawn) plan.withdrawn.push(header.id)
      else if (modifiedLater(header, row)) plan.changed.push(header)
    } else if (!header.withdrawn && postedSince(postedOn(header), since)) added.push(header)
  }
  // A partial load stays a random sample only if additions fall inside the part already read.
  if (stretch === undefined) plan.missing = added
  else {
    const inside = new Set(
      (await readingOrder(added.map((header) => header.id)))
        .filter(({ digest }) => digest <= stretch)
        .map(({ id }) => id),
    )
    plan.missing = added.filter((header) => inside.has(header.id))
  }
  // A document for which the API listed nothing says nothing about its comments. An empty answer
  // is more likely a fault than every comment on it being gone.
  const documents = new Set<unknown>()
  for (const { relationships } of headers.values()) {
    documents.add(relationships.commentOnDocumentId)
    documents.add(relationships.commentOn)
  }
  documents.delete(undefined)
  for (const [id, row] of saved) {
    if (headers.has(id)) continue
    if ([row.commentOnDocumentId, row.commentOn].some((value) => documents.has(value))) plan.removed.push(id)
    else plan.unchecked++
  }
  return plan
}

/** Merge fetched details into the collection, in sample order. */
export async function applyCheck(
  plan: Plan,
  saved: ReadonlyMap<string, RawRow>,
  fetched: ReadonlyMap<string, RawRow | null>,
  since: string,
  on: string,
) {
  const rows = new Map(saved)
  const check: OfficialCheck = {
    on,
    added: 0,
    updated: 0,
    removed: plan.removed.length,
    withdrawn: plan.withdrawn.length,
    unchecked: plan.unchecked,
  }
  for (const id of [...plan.removed, ...plan.withdrawn]) rows.delete(id)
  const isWithdrawn = (row: RawRow) => row.withdrawn === true || row.withdrawn === 'true'
  for (const { id } of plan.changed) {
    const row = fetched.get(id)
    if (!row) check.unchecked++
    else if (isWithdrawn(row)) {
      rows.delete(id)
      check.withdrawn++
    } else {
      rows.set(id, row)
      check.updated++
    }
  }
  for (const { id } of plan.missing) {
    const row = fetched.get(id)
    if (!row) check.unchecked++
    else if (!isWithdrawn(row) && postedSince(normalizeRow(row).posted, since)) {
      rows.set(id, row)
      check.added++
    }
  }
  const order = await readingOrder(rows.keys())
  return { rows: order.map(({ id }) => rows.get(id)!), check }
}
