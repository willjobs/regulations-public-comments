import type { AdapterEvent, Collection, Dataset, MirrorProgress, Source } from './contracts'
import { example } from './fixture'
import { normalizeRow } from './files'
import { emptyProgress, lookupMirror, readComments, unreadableCount } from './mirror'
import { saveCheckpoint, type Checkpoint, type RawRow } from './storage'
import { WorkerClient } from './worker/client'

import { official, parseSource } from './references'

export { parseSource }
export const demoLimit = 4

// Key validation and resolution share the lazily initialized Python runtime.
let acquisition: WorkerClient | undefined
const failedInitialCheckpoints = new WeakSet<Map<string, RawRow>>()
function acquisitionWorker() {
  if (!acquisition || acquisition.isClosed) acquisition = new WorkerClient('regulations-gov')
  return acquisition
}

export function closeAcquisition() {
  acquisition?.close()
  acquisition = undefined
}

export interface CollectionFreshness {
  counts: [string, number | null][] | null
  latest: string
}

type Next = {
  row: RawRow | null
  expected: number | null
  missing: number
  unseen: number
  previewLimitReached: boolean
}

/** Saves checkpoints and publishes progress for one collection run. */
function recorder(
  request: Collection,
  saved: Map<string, RawRow>,
  emit: (event: AdapterEvent) => void,
  publishDataset: boolean,
  state: () => Omit<Checkpoint, 'request'>,
) {
  let writeEnabled = request.persist
  let storageIssue: string | undefined
  const batch: RawRow[] = []
  return {
    batch,
    get storageIssue() {
      return storageIssue
    },
    async checkpoint(mode: 'replace' | 'recover' | 'update' = 'update') {
      if (writeEnabled) {
        try {
          await saveCheckpoint({ request, ...state() }, batch, mode, {
            firstRowIndex: saved.size - batch.length,
          })
          failedInitialCheckpoints.delete(saved)
        } catch (error) {
          if (mode === 'replace') failedInitialCheckpoints.add(saved)
          writeEnabled = false
          storageIssue = `${error instanceof Error ? error.message : 'Could not save local data.'} Progress can be resumed in this tab.`
        }
      }
      batch.length = 0
    },
    async start(resume: boolean) {
      if (resume && request.persist) batch.push(...saved.values())
      if (request.persist)
        await this.checkpoint(
          !resume ? 'replace' : failedInitialCheckpoints.has(saved) ? 'recover' : 'update',
        )
    },
    publish(withDataset = true) {
      const { complete, expected, issue, mirror } = state()
      emit({ type: 'progress', collected: saved.size, expected, ...(mirror ? { mirror } : {}) })
      if (withDataset && publishDataset && (saved.size || complete))
        emit({
          type: 'stage',
          stage: 'loaded',
          dataset: collectionDataset(request, [...saved.values()], !complete || !!issue, expected, mirror),
        })
      if (storageIssue) emit({ type: 'error', reason: storageIssue })
    },
  }
}

export const adapter = {
  example: () => example,
  resolve: parseSource,
  validateKey: (key: string) => acquisitionWorker().run<boolean>('validate', { key }),
  lookup: (source: Source, key: string) => acquisitionWorker().run<Source>('resolve', { source, key }),
  lookupMirror,

  async freshness(request: Collection, key: string, signal: AbortSignal) {
    const client = new WorkerClient('collection-freshness')
    const close = () => client.close()
    signal.addEventListener('abort', close, { once: true })
    try {
      signal.throwIfAborted()
      return await client.run<CollectionFreshness>('freshness', { request, key })
    } finally {
      signal.removeEventListener('abort', close)
      client.close()
    }
  },

  async collect(
    request: Collection,
    key: string,
    saved: Map<string, RawRow>,
    signal: AbortSignal,
    emit: (event: AdapterEvent) => void,
    { resume = false, publishDataset = true }: { resume?: boolean; publishDataset?: boolean } = {},
  ) {
    let expected: number | undefined
    let missing = 0
    let finished = false
    let issue: string | undefined
    let publishedAt = 0
    const record = recorder(request, saved, emit, publishDataset, () => ({
      complete: finished,
      expected,
      issue,
    }))
    const client = acquisitionWorker()
    const cancel = () => {
      if (acquisition === client) closeAcquisition()
      else client.close()
    }
    signal.addEventListener('abort', cancel, { once: true })
    const publish = () => {
      publishedAt = performance.now()
      record.publish()
    }
    try {
      await record.start(resume)
      signal.throwIfAborted()
      await client.run('collect', { request, key, saved: [...saved.values()] }, (message) =>
        emit({ type: 'activity', message }),
      )
      let traversed = 0
      while (saved.size < request.limit || traversed === 0) {
        signal.throwIfAborted()
        const next = await client.run<Next>('next', null)
        signal.throwIfAborted()
        traversed++
        expected = next.expected ?? expected
        missing = next.missing
        if (!next.row) {
          finished = true
          const stale = next.previewLimitReached ? 0 : next.unseen
          if (next.previewLimitReached || missing || stale)
            issue = [
              next.previewLimitReached ? 'The free preview reached its request limit.' : '',
              missing ? `${missing} comment details were unavailable.` : '',
              stale ? `${stale} saved records were absent on restart. Earlier copies were retained.` : '',
            ]
              .filter(Boolean)
              .join(' ')
          break
        }
        const row = next.row
        const { posted } = normalizeRow(row)
        if ((!request.since || (posted && posted >= request.since)) && !saved.has(row.commentId)) {
          saved.set(row.commentId, row)
          record.batch.push(row)
        }
        if (traversed % 5 === 0 || (saved.size === 1 && record.batch.length)) {
          await record.checkpoint()
          if (!publishedAt || performance.now() - publishedAt >= 500) publish()
        }
      }
      if (!finished) {
        finished = true
        issue = request.preview
          ? 'The free preview reached its comment limit.'
          : 'The record limit was reached. This is a bounded collection.'
        if (missing) issue += ` ${missing} comment details were unavailable.`
      }
    } catch (error) {
      issue = signal.aborted
        ? 'Collection paused. Resume to continue from saved records.'
        : error instanceof Error
          ? error.message
          : 'Collection stopped unexpectedly.'
    } finally {
      signal.removeEventListener('abort', cancel)
      // Save any rows already received even when termination interrupts a request.
      await record.checkpoint()
      if (finished && !signal.aborted) await client.run('closeCollection', null).catch(() => {})
      publish()
      if (issue) emit({ type: 'error', reason: [issue, record.storageIssue].filter(Boolean).join(' ') })
      if ((!finished || signal.aborted) && acquisition === client) closeAcquisition()
    }
    return { complete: finished, missing, expected, issue }
  },

  /** Load from the Mirrulations archive. It needs no key and no Python worker. */
  async collectMirror(
    request: Collection,
    saved: Map<string, RawRow>,
    signal: AbortSignal,
    emit: (event: AdapterEvent) => void,
    {
      resume = false,
      publishDataset = true,
      progress: previous,
      fresh = false,
    }: { resume?: boolean; publishDataset?: boolean; progress?: MirrorProgress; fresh?: boolean } = {},
  ) {
    const progress: MirrorProgress = previous ? { ...previous, retry: [...previous.retry] } : emptyProgress()
    const snapshot = () => ({ ...progress, retry: [...progress.retry] })
    let finished = false
    let issue: string | undefined
    const record = recorder(request, saved, emit, publishDataset, () => ({
      complete: finished,
      issue,
      mirror: snapshot(),
    }))
    const now = () => performance.now()
    let savedAt = now()
    let reportedAt = 0
    let publishedAt = 0
    // Each dataset publication costs time in proportion to its size, so publish at doubling sizes.
    let publishedSize = 0
    const publish = (withDataset: boolean) => {
      reportedAt = now()
      if (withDataset) {
        publishedAt = reportedAt
        publishedSize = saved.size
      }
      record.publish(withDataset)
    }
    try {
      await record.start(resume)
      const { order } = await readComments({
        docket: request.source.docket,
        documentId: request.scope === 'document' ? request.source.id : undefined,
        since: request.since,
        limit: request.limit,
        saved,
        progress,
        signal,
        fresh,
        onActivity: (message) => emit({ type: 'activity', message }),
        onRow: (row) => {
          saved.set(row.commentId, row)
          record.batch.push(row)
        },
        onProgress: async () => {
          if (record.batch.length >= 200 || now() - savedAt >= 1000) {
            await record.checkpoint()
            savedAt = now()
          }
          const grown = saved.size > 0 && saved.size >= publishedSize * 2 && now() - publishedAt >= 1000
          if (grown || now() - reportedAt >= 300) publish(grown)
        },
      })
      // Restore sample order after retries, and save every row in its new position.
      if (order) {
        const rows = order.flatMap(({ id }) => saved.get(id) ?? [])
        if (rows.length === saved.size) {
          saved.clear()
          for (const row of rows) saved.set(row.commentId, row)
          record.batch.length = 0
          record.batch.push(...rows)
        }
      }
      finished = true
      const unreadable = unreadableCount(progress)
      issue =
        [
          saved.size >= request.limit && progress.checked < progress.archived
            ? 'The record limit was reached. These comments are a random sample of the archive.'
            : '',
          unreadable
            ? `${unreadable.toLocaleString()} ${unreadable === 1 ? 'comment' : 'comments'} could not be read from the archive.`
            : '',
        ]
          .filter(Boolean)
          .join(' ') || undefined
    } catch (error) {
      issue = signal.aborted
        ? 'Collection paused. Resume to continue from saved records.'
        : error instanceof Error
          ? error.message
          : 'Loading stopped unexpectedly.'
    } finally {
      await record.checkpoint()
      publish(true)
      if (issue) emit({ type: 'error', reason: [issue, record.storageIssue].filter(Boolean).join(' ') })
    }
    return {
      complete: finished,
      missing: unreadableCount(progress),
      expected: undefined,
      issue,
      mirror: snapshot(),
    }
  },
}

export function collectionDataset(
  request: Collection,
  rows: RawRow[],
  partial: boolean,
  expected?: number,
  mirror?: MirrorProgress,
): Dataset {
  const { source, scope, since } = request
  const fromMirror = request.via === 'mirror'
  const sample = fromMirror && !!mirror && mirror.checked < mirror.archived
  return {
    title: scope === source.kind ? source.title : source.docket,
    source: scope === source.kind ? source.url : `${official}/docket/${source.docket}`,
    description: [
      fromMirror ? mirrorDescription(mirror, sample) : 'Regulations.gov public records',
      expected === undefined ? '' : `${expected.toLocaleString()} API-reported public records`,
      since ? `Posted on or after ${since}` : '',
    ]
      .filter(Boolean)
      .join(' · '),
    officialSummary: source.officialSummary,
    records: rows.map(normalizeRow),
    origin: 'live',
    checkpointId: request.persist ? request.id : undefined,
    partial,
    messages: [],
    topics: [],
    smartQueries: {},
    snapshot: request.startedAt?.slice(0, 10),
    provenance: {
      scope,
      source: source.id,
      recordLimit: request.limit,
      ...(request.preview ? { preview: true } : {}),
      since,
      expected,
      collectedFrom: request.startedAt,
      ...(fromMirror
        ? {
            via: 'mirror',
            archive: 'Mirrulations archive of Regulations.gov',
            archiveUpdated: mirror?.updated,
            archiveComments: mirror?.archived,
            randomSample: sample,
            withdrawnLeftOut: mirror?.withdrawn,
            unreadableComments: mirror ? unreadableCount(mirror) : undefined,
          }
        : {}),
    },
  }
}

function mirrorDescription(mirror: MirrorProgress | undefined, sample: boolean) {
  const count = (value: number) => value.toLocaleString()
  const unreadable = mirror ? unreadableCount(mirror) : 0
  return [
    'Public comments from the Mirrulations archive of Regulations.gov',
    mirror?.updated ? `Archive last updated ${mirror.updated}` : '',
    mirror ? `${count(mirror.archived)} comments in the docket's archive` : '',
    sample ? 'Partial load: a random sample' : '',
    mirror?.withdrawn ? `${count(mirror.withdrawn)} withdrawn left out` : '',
    unreadable ? `${count(unreadable)} unreadable or unavailable` : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
