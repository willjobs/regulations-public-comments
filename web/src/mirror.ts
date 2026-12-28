// Keyless loading from the Mirrulations archive, a public S3 copy of Regulations.gov API JSON.
// Parsing and ordering are pure functions. Fetching is below them. Nothing here needs Python.
import type { MirrorProgress, Source } from './contracts'
import { normalizeRow } from './files'
import type { RawRow } from './storage'

export const mirrorOrigin = 'https://mirrulations.s3.amazonaws.com'

export const mirrorConfig = {
  concurrency: 32,
  /** First retry delay. Each further retry doubles it. */
  retryDelay: 500,
  retries: 3,
  timeout: 30_000,
  /** Loading stops when more than this many files, and more than this share of them, fail. */
  failureFloor: 10,
  failureShare: 0.02,
  listingLifetime: 5 * 60_000,
}

const listingLimit = 4_000_000
const fileLimit = 5_000_000
const dayMs = 86_400_000
const identifier = /^[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*$/

export interface MirrorFile {
  key: string
  modified: number
  etag: string
}

export type Resource = {
  id: string
  attributes: Record<string, unknown>
  relationships?: Record<string, unknown>
}

export interface Copy {
  resource: Resource
  included?: unknown[]
}

export class MirrorError extends Error {
  constructor(
    message: string,
    /** Whether trying again later could succeed. */
    readonly transient = false,
  ) {
    super(message)
  }
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)

// ---------------------------------------------------------------- Parsing and ordering

export function folderPrefix(docket: string, folder: 'comments' | 'documents' | 'docket') {
  if (!identifier.test(docket) || !/[-_]/.test(docket)) throw new MirrorError('Invalid docket ID.')
  // The agency is the first segment, also for IDs such as EPA_FRDOC_0001.
  return `raw-data/${docket.split(/[-_]/)[0]}/${docket}/text-${docket}/${folder}/`
}

/** Encode every character but the path separators. S3 treats a bare parenthesis inconsistently. */
export function fileUrl(key: string) {
  const path = key
    .split('/')
    .map((part) => {
      if (part === '.' || part === '..') throw new MirrorError('Invalid archive file name.')
      return encodeURIComponent(part).replace(
        /[!'()*]/g,
        (character) => '%' + character.charCodeAt(0).toString(16).toUpperCase(),
      )
    })
    .join('/')
  return `${mirrorOrigin}/${path}`
}

export function parseListing(xml: string): { files: MirrorFile[]; next?: string } {
  const invalid = () => new MirrorError('The archive sent an unreadable file list.', true)
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw invalid()
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  if (
    document.getElementsByTagName('parsererror').length ||
    document.documentElement?.localName !== 'ListBucketResult'
  )
    throw invalid()
  const child = (node: Element, name: string) =>
    Array.from(node.children).find((element) => element.localName === name)?.textContent ?? undefined
  const files: MirrorFile[] = []
  for (const node of Array.from(document.documentElement.children)) {
    if (node.localName !== 'Contents') continue
    const key = child(node, 'Key')
    const modified = Date.parse(child(node, 'LastModified') ?? '')
    if (!key || !Number.isFinite(modified)) throw invalid()
    files.push({ key, modified, etag: (child(node, 'ETag') ?? '').replaceAll('"', '') })
  }
  const truncated = child(document.documentElement, 'IsTruncated')
  if (truncated !== 'true' && truncated !== 'false') throw invalid()
  const next = child(document.documentElement, 'NextContinuationToken')
  if (truncated === 'true' && !next) throw invalid()
  return { files, ...(truncated === 'true' ? { next } : {}) }
}

/**
 * Add files named `{ID}.json` or `{ID}(n).json` to the copies of their ID. `{ID}_UNAVAILABLE` marks an ID
 * that the archive failed to fetch. Other names are ignored.
 */
export function groupFiles(
  files: MirrorFile[],
  prefix: string,
  groups = new Map<string, MirrorFile[]>(),
  marked = new Set<string>(),
) {
  for (const file of files) {
    if (!file.key.startsWith(prefix)) continue
    const filename = file.key.slice(prefix.length)
    const marker = /^([^/()]+)_UNAVAILABLE(?:\(\d+\))?$/.exec(filename)
    if (marker && identifier.test(marker[1])) marked.add(marker[1])
    const name = /^([^/()]+)(?:\(\d+\))?\.json$/.exec(filename)
    if (!name || !identifier.test(name[1])) continue
    const copies = groups.get(name[1])
    if (copies) copies.push(file)
    else groups.set(name[1], [file])
  }
  return groups
}

/** Copies in the order they were archived. The last one with an ETag stands for all with the same bytes. */
export function distinctCopies(files: MirrorFile[]) {
  if (files.length === 1) return files
  const latest = new Map(files.map((file) => [file.etag || file.key, file]))
  for (const file of files) {
    const name = file.etag || file.key
    if (file.modified > latest.get(name)!.modified) latest.set(name, file)
  }
  return [...latest.values()].sort((a, b) => a.modified - b.modified)
}

export function parseResource(body: string, id: string, type: string): Copy {
  let value: unknown
  try {
    value = JSON.parse(body)
  } catch {
    throw new MirrorError('The archive file is not valid JSON.')
  }
  const data = isObject(value) ? value.data : undefined
  if (
    !isObject(value) ||
    !isObject(data) ||
    data.id !== id ||
    (data.type !== undefined && data.type !== type) ||
    !isObject(data.attributes) ||
    (value.included !== undefined && value.included !== null && !Array.isArray(value.included))
  )
    throw new MirrorError('The archive file does not hold the expected record.')
  return {
    resource: {
      id,
      attributes: data.attributes,
      ...(isObject(data.relationships) ? { relationships: data.relationships } : {}),
    },
    ...(Array.isArray(value.included) ? { included: value.included } : {}),
  }
}

export const isWithdrawn = (copy: Copy) => {
  const value = copy.resource.attributes.withdrawn
  return value === true || value === 'true'
}

const modified = (copy: Copy) => {
  const value = copy.resource.attributes.modifyDate
  const time = typeof value === 'string' ? Date.parse(value) : NaN
  return Number.isFinite(time) ? time : -Infinity
}

/** The newest modification wins. On a tie, a withdrawn copy wins, then the one archived last. */
export function selectCopy(copies: Copy[]) {
  return copies.reduce((best, copy) => {
    const difference = modified(copy) - modified(best)
    if (difference > 0) return copy
    return !(difference < 0) && (isWithdrawn(copy) || !isWithdrawn(best)) ? copy : best
  })
}

export function belongsToDocument(copy: Copy, documentId: string, objectId?: string) {
  const { commentOnDocumentId, commentOn } = copy.resource.attributes
  if (commentOnDocumentId) return commentOnDocumentId === documentId
  return !!objectId && commentOn === objectId
}

/** True when every copy was archived too long before the date to have been posted on or after it. */
export function skippable(files: MirrorFile[], since: string) {
  const cutoff = Date.parse(`${since}T00:00:00Z`) - dayMs
  return Number.isFinite(cutoff) && files.every((file) => file.modified < cutoff)
}

const omitted = new Set([
  'commentId',
  'id',
  'sqltime',
  'displayProperties',
  'highlightedContent',
  'fileFormats',
  'attachmentLinks',
  'attachments',
])

/** The same flattened fields as rows collected through the API. See `_exports/normalization.py`. */
export function commentRow(copy: Copy, relationships: Record<string, string> = {}): RawRow {
  const { resource, included } = copy
  const attributes = { ...resource.attributes }
  for (const [name, value] of Object.entries(relationships))
    if (attributes[name] === null || attributes[name] === undefined || attributes[name] === '')
      attributes[name] = value
  const row: RawRow = { commentId: resource.id }
  for (const [name, value] of Object.entries(attributes)) {
    if (omitted.has(name) || name === '__proto__') continue
    if (Array.isArray(value) && value.every((element) => typeof element === 'string'))
      row[name] = value.join(' ')
    else if (value && typeof value === 'object') row[name] = JSON.stringify(value)
    else row[name] = value
  }
  row.rawAttributes = JSON.stringify(attributes)

  const attachments: unknown[] = (included ?? []).filter(
    (item) => isObject(item) && item.type === 'attachments',
  )
  // Keep the count when the file names attachments that it does not describe.
  const linkage = isObject(resource.relationships?.attachments)
    ? resource.relationships.attachments.data
    : undefined
  if (Array.isArray(linkage)) {
    const present = new Set(attachments.map((item) => (item as Record<string, unknown>).id))
    for (const link of linkage)
      if (
        isObject(link) &&
        link.type === 'attachments' &&
        typeof link.id === 'string' &&
        !present.has(link.id)
      )
        attachments.push({ id: link.id, type: 'attachments' })
  }
  row.attachmentLinks = attachments
    .flatMap((item) => {
      const fields = (item as Record<string, unknown>).attributes
      const formats = isObject(fields) && Array.isArray(fields.fileFormats) ? fields.fileFormats : []
      return formats.map((format) => (isObject(format) ? format.fileUrl : undefined))
    })
    .filter((url) => typeof url === 'string' && url)
    .join('|')
  row.attachments = JSON.stringify(attachments)
  return row
}

const pause = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

/** Sort by the SHA-256 of each ID, so that any prefix of the order is a random sample. */
export async function readingOrder(ids: Iterable<string>, signal?: AbortSignal) {
  const all = [...ids]
  const encoder = new TextEncoder()
  const order: { id: string; digest: string }[] = []
  const size = 1000
  for (let start = 0; start < all.length; start += size) {
    signal?.throwIfAborted()
    order.push(
      ...(await Promise.all(
        all.slice(start, start + size).map(async (id) => {
          const digest = await crypto.subtle.digest('SHA-256', encoder.encode(id))
          return {
            id,
            digest: Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join(''),
          }
        }),
      )),
    )
    if (start + size < all.length) await pause()
  }
  return order.sort((a, b) => (a.digest < b.digest ? -1 : Number(a.digest > b.digest)))
}

// ---------------------------------------------------------------- Fetching

function wait(delay: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal?.throwIfAborted()
    const abort = () => {
      clearTimeout(timer)
      reject(signal!.reason)
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort)
      resolve()
    }, delay)
    signal?.addEventListener('abort', abort, { once: true })
  })
}

async function readBody(response: Response, limit: number) {
  const tooLarge = () => new MirrorError('The archive file is larger than expected.')
  if (Number(response.headers.get('content-length') ?? 0) > limit) throw tooLarge()
  const reader = response.body?.getReader()
  if (!reader) return ''
  const decoder = new TextDecoder()
  let text = ''
  let size = 0
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return text + decoder.decode()
    size += value.byteLength
    if (size > limit) {
      void reader.cancel().catch(() => {})
      throw tooLarge()
    }
    text += decoder.decode(value, { stream: true })
  }
}

async function attempt(url: string, limit: number, signal?: AbortSignal) {
  const controller = new AbortController()
  const abort = () => controller.abort(signal?.reason)
  signal?.addEventListener('abort', abort, { once: true })
  const timer = setTimeout(() => controller.abort(), mirrorConfig.timeout)
  try {
    const response = await fetch(url, {
      credentials: 'omit',
      redirect: 'error',
      referrerPolicy: 'no-referrer',
      signal: controller.signal,
    })
    if (!response.ok) {
      void response.body?.cancel().catch(() => {})
      throw new MirrorError(
        `The archive returned HTTP ${response.status}.`,
        response.status >= 500 || response.status === 429 || response.status === 408,
      )
    }
    return await readBody(response, limit)
  } catch (error) {
    signal?.throwIfAborted()
    if (error instanceof MirrorError) throw error
    throw new MirrorError('Could not reach the Mirrulations archive.', true)
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', abort)
  }
}

async function fetchText(url: string, limit: number, signal?: AbortSignal, retries = mirrorConfig.retries) {
  for (let retry = 0; ; retry++) {
    signal?.throwIfAborted()
    try {
      return await attempt(url, limit, signal)
    } catch (error) {
      if (!(error instanceof MirrorError) || !error.transient || retry >= retries) throw error
      await wait(mirrorConfig.retryDelay * 2 ** retry * (1 + Math.random() / 2), signal)
    }
  }
}

/** Run at most `size` tasks at once. */
function limiter(size: number) {
  let active = 0
  const waiting: (() => void)[] = []
  return async <T>(task: () => Promise<T>) => {
    if (active >= size) await new Promise<void>((resolve) => waiting.push(resolve))
    else active++
    try {
      return await task()
    } finally {
      const next = waiting.shift()
      if (next) next()
      else active--
    }
  }
}

async function list(
  prefix: string,
  signal?: AbortSignal,
  onPage?: (groups: number) => void,
  retries?: number,
) {
  const groups = new Map<string, MirrorFile[]>()
  const marked = new Set<string>()
  const tokens = new Set<string>()
  let token: string | undefined
  let updated = -Infinity
  do {
    const query = new URLSearchParams({ 'list-type': '2', prefix })
    if (token) query.set('continuation-token', token)
    const page = parseListing(await fetchText(`${mirrorOrigin}/?${query}`, listingLimit, signal, retries))
    groupFiles(page.files, prefix.slice(0, prefix.lastIndexOf('/') + 1), groups, marked)
    for (const file of page.files) updated = Math.max(updated, file.modified)
    token = page.next
    if (token) {
      if (tokens.has(token) || tokens.size >= 2000)
        throw new MirrorError('The archive file list did not end.')
      tokens.add(token)
    }
    onPage?.(groups.size)
  } while (token)
  let reads = 0
  for (const files of groups.values()) reads += distinctCopies(files).length
  return {
    groups,
    marked,
    /** Newest archive time in the listing, in milliseconds. */
    latest: Number.isFinite(updated) ? updated : 0,
    /** Marked IDs with no JSON file. */
    unavailable: [...marked].filter((id) => !groups.has(id)),
    /** Files to fetch to read every comment. */
    reads,
    updated: Number.isFinite(updated) ? new Date(updated).toISOString().slice(0, 10) : undefined,
  }
}

export type Listing = Awaited<ReturnType<typeof list>>

const hex = async (text: string) =>
  Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('')

/**
 * One short digest of the comment IDs, the contents of their copies and the unavailable markers.
 * It changes when a comment or copy is added or removed, and not when the same bytes are uploaded again.
 */
export function listingFingerprint({ groups, marked }: Listing) {
  const lines = [...groups].map(
    ([id, files]) => `${id} ${[...new Set(files.map((file) => file.etag))].sort().join(' ')}`,
  )
  for (const id of marked) lines.push(`${id}_UNAVAILABLE`)
  return hex(lines.sort().join('\n'))
}

/**
 * Whether the archive has changed since a collection was read from it. A collection saved without
 * a fingerprint is compared by time.
 */
export async function archiveChanged(
  docket: string,
  { fingerprint }: { fingerprint?: string },
  startedAt: string,
  signal?: AbortSignal,
) {
  const listing = await listComments(docket, { signal, fresh: true })
  return fingerprint
    ? (await listingFingerprint(listing)) !== fingerprint
    : listing.latest > Date.parse(startedAt)
}

// One docket's comment list is shared by the count shown before loading, loading and resuming.
let shared:
  | {
      docket: string
      controller: AbortController
      promise: Promise<Listing>
      listeners: Set<(count: number) => void>
      users: number
      finished?: number
    }
  | undefined

export function clearListings() {
  shared?.controller.abort()
  shared = undefined
}

export async function listComments(
  docket: string,
  {
    signal,
    fresh = false,
    onPage,
  }: { signal?: AbortSignal; fresh?: boolean; onPage?: (count: number) => void } = {},
): Promise<Listing> {
  signal?.throwIfAborted()
  const prefix = folderPrefix(docket, 'comments')
  if (
    !shared ||
    shared.docket !== docket ||
    shared.controller.signal.aborted ||
    (shared.finished !== undefined && (fresh || Date.now() - shared.finished > mirrorConfig.listingLifetime))
  ) {
    if (shared && !shared.users) shared.controller.abort()
    const controller = new AbortController()
    const listeners = new Set<(count: number) => void>()
    const entry: NonNullable<typeof shared> = {
      docket,
      controller,
      listeners,
      users: 0,
      promise: list(prefix, controller.signal, (count) => listeners.forEach((listener) => listener(count))),
    }
    entry.promise.then(
      () => (entry.finished = Date.now()),
      () => {
        if (shared === entry) shared = undefined
      },
    )
    shared = entry
  }
  const entry = shared
  entry.users++
  if (onPage) entry.listeners.add(onPage)
  let abort: (() => void) | undefined
  try {
    return await Promise.race([
      entry.promise,
      new Promise<never>((_, reject) => {
        abort = () => reject(signal!.reason)
        signal?.addEventListener('abort', abort, { once: true })
      }),
    ])
  } finally {
    if (abort) signal?.removeEventListener('abort', abort)
    if (onPage) entry.listeners.delete(onPage)
    // Stop a listing that no one is waiting for.
    if (!--entry.users && entry.finished === undefined && signal?.aborted) {
      entry.controller.abort()
      if (shared === entry) shared = undefined
    }
  }
}

/**
 * The newest readable copy of a docket or document, or undefined when the archive lacks it.
 * It gives up after one retry, so that a lookup can fall back to the official API.
 */
export async function readRecord(
  docket: string,
  folder: 'documents' | 'docket',
  id: string,
  signal?: AbortSignal,
) {
  if (!identifier.test(id)) throw new MirrorError('Invalid record ID.')
  const retries = Math.min(1, mirrorConfig.retries)
  const { groups } = await list(folderPrefix(docket, folder) + id, signal, undefined, retries)
  const files = groups.get(id)
  if (!files) return
  const limit = limiter(mirrorConfig.concurrency)
  const type = folder === 'docket' ? 'dockets' : 'documents'
  const results = await Promise.allSettled(
    distinctCopies(files).map((file) =>
      limit(async () =>
        parseResource(await fetchText(fileUrl(file.key), fileLimit, signal, retries), id, type),
      ),
    ),
  )
  signal?.throwIfAborted()
  const copies = results.flatMap((result) => (result.status === 'fulfilled' ? [result.value] : []))
  if (!copies.length) throw new MirrorError('The archive record could not be read.', true)
  return selectCopy(copies).resource
}

/** The title of the referenced docket or document, or undefined when the archive lacks it. */
export async function lookupMirror(source: Source, signal?: AbortSignal): Promise<Source | undefined> {
  const record = await readRecord(
    source.docket,
    source.kind === 'document' ? 'documents' : 'docket',
    source.id,
    signal,
  )
  if (!record) return
  const { title } = record.attributes
  return { ...source, title: typeof title === 'string' && title.trim() ? title : source.title }
}

export const emptyProgress = (): MirrorProgress => ({
  archived: 0,
  checked: 0,
  files: 0,
  unavailable: [],
  withdrawn: 0,
  damaged: [],
  retry: [],
  after: '',
})

export const unreadableCount = (progress: MirrorProgress) =>
  progress.unavailable.length + progress.damaged.length + progress.retry.length

/** Stop counting comments as unreadable once they are loaded, as when the official API had them. */
export function withoutLoaded(progress: MirrorProgress, loaded: { has(id: string): boolean }) {
  const missing = (ids: string[]) => ids.filter((id) => !loaded.has(id))
  return {
    ...progress,
    unavailable: missing(progress.unavailable),
    damaged: missing(progress.damaged),
    retry: missing(progress.retry),
  }
}

type Outcome = { copy?: Copy; files?: number; failure?: MirrorError }

export interface ReadOptions {
  docket: string
  /** Set to load the comments on one document. */
  documentId?: string
  since: string
  limit: number
  /** Rows already loaded, which are not fetched again. */
  saved: ReadonlyMap<string, RawRow>
  /** Where an earlier run stopped. Updated in place. */
  progress: MirrorProgress
  signal: AbortSignal
  fresh?: boolean
  /** When the collection was first started. Used by checkpoints saved without listing times. */
  startedAt?: string
  onActivity?: (message: string) => void
  onRow: (row: RawRow) => void
  /** Called after each ID in order. Rows passed to `onRow` are covered by `progress`. */
  onProgress: () => void | Promise<void>
}

/** Read comments in sample order until the limit or the end of the archive. */
export async function readComments(options: ReadOptions) {
  const { docket, documentId, since, limit, saved, progress, signal, onRow, onProgress } = options
  signal.throwIfAborted()
  const run = new AbortController()
  const abort = () => run.abort(signal.reason)
  signal.addEventListener('abort', abort, { once: true })
  try {
    options.onActivity?.('Listing comments in the archive')
    const listing = await listComments(docket, {
      signal: run.signal,
      fresh: options.fresh,
      onPage: (count) =>
        options.onActivity?.(`Listing comments in the archive · ${count.toLocaleString()} found`),
    })
    progress.archived = listing.groups.size
    progress.unavailable = listing.unavailable.filter((id) => !saved.has(id))
    progress.updated = listing.updated
    let objectId: string | undefined
    if (documentId) {
      const document = await readRecord(docket, 'documents', documentId, run.signal)
      if (!document) throw new MirrorError('The Mirrulations archive does not have this document.')
      if (typeof document.attributes.objectId === 'string') objectId = document.attributes.objectId
    }
    options.onActivity?.('Loading comments from the archive')
    const order = await readingOrder(listing.groups.keys(), run.signal)
    // Files that failed for a passing reason are tried first. Then continue from where the run stopped.
    const retry = new Set(progress.retry)
    progress.retry = progress.retry.filter((id) => listing.groups.has(id))
    const fingerprint = await listingFingerprint(listing)
    // Comments added since an earlier run can sort before the place where it stopped. Read those
    // archived since then. An unchanged listing has none.
    let late: typeof order = []
    if (!progress.after) progress.fingerprint = fingerprint
    else if (progress.fingerprint !== fingerprint) {
      const read = progress.seen ?? (Date.parse(options.startedAt ?? '') || 0)
      // A little overlap covers files uploaded while the archive was being listed.
      late = order.filter(
        ({ id, digest }) =>
          digest <= progress.after &&
          !saved.has(id) &&
          !retry.has(id) &&
          listing.groups.get(id)!.some((file) => file.modified > read - 60_000),
      )
      progress.checked = order.filter(({ digest }) => digest <= progress.after).length
    }
    const queue = [
      ...order.filter(({ id }) => retry.has(id)).map((entry) => ({ ...entry, again: true })),
      ...late.map((entry) => ({ ...entry, again: true })),
      ...order
        .filter(({ id, digest }) => digest > progress.after && !retry.has(id))
        .map((entry) => ({ ...entry, again: false })),
    ]
    let repeats = queue.filter(({ again }) => again).length
    if (!late.length) progress.seen = listing.latest
    const request = limiter(mirrorConfig.concurrency)

    const read = async (id: string): Promise<Outcome> => {
      const files = listing.groups.get(id)!
      if (saved.has(id) || (since && skippable(files, since))) return {}
      const distinct = distinctCopies(files)
      try {
        const copies = await Promise.all(
          distinct.map((file) =>
            request(async () =>
              parseResource(await fetchText(fileUrl(file.key), fileLimit, run.signal), id, 'comments'),
            ),
          ),
        )
        return { copy: selectCopy(copies), files: distinct.length }
      } catch (error) {
        const failure = error instanceof MirrorError ? error : new MirrorError('Unreadable file.', true)
        return { failure, files: distinct.length }
      }
    }

    const pending: Promise<Outcome>[] = []
    let next = 0
    let attempted = 0
    let failed = 0
    let loaded = saved.size
    for (let index = 0; index < queue.length && loaded < limit; index++) {
      while (next < queue.length && pending.length < mirrorConfig.concurrency)
        pending.push(read(queue[next++].id))
      const outcome = await pending.shift()!
      signal.throwIfAborted()
      const { id, digest, again } = queue[index]
      let failure = outcome.failure
      progress.files += outcome.files ?? 0
      if (outcome.copy) {
        attempted++
        const copy = outcome.copy
        if (isWithdrawn(copy)) progress.withdrawn++
        else if (!documentId || belongsToDocument(copy, documentId, objectId)) {
          try {
            const row = commentRow(
              copy,
              documentId
                ? { commentOnDocumentId: documentId, ...(objectId ? { commentOn: objectId } : {}) }
                : {},
            )
            const { posted } = normalizeRow(row)
            if (!since || (posted && posted >= since)) {
              onRow(row)
              loaded++
            }
          } catch {
            failure = new MirrorError('The comment has fields that cannot be read.')
          }
        }
      }
      if (again) {
        progress.damaged = progress.damaged.filter((other) => other !== id)
        progress.retry = progress.retry.filter((other) => other !== id)
        if (!--repeats) progress.seen = listing.latest
      } else {
        progress.checked++
        progress.after = digest
      }
      if (failure) {
        if (!outcome.copy) attempted++
        failed++
        if (failure.transient) progress.retry.push(id)
        else progress.damaged = [...progress.damaged, id]
        if (failed > mirrorConfig.failureFloor && failed > attempted * mirrorConfig.failureShare)
          throw new MirrorError(
            `${failed.toLocaleString()} archive files could not be read, so loading stopped. Check your connection and resume.`,
          )
      }
      await onProgress()
    }
    if (failed && failed === attempted && !saved.size)
      throw new MirrorError('No archive files could be read. Check your connection and retry.')
    // Retried rows arrive late. The caller restores sample order so that shared links still match.
    return { order: retry.size || late.length ? order : undefined }
  } finally {
    signal.removeEventListener('abort', abort)
    run.abort()
  }
}
