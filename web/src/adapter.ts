import type { AdapterEvent, Collection, Dataset, Source } from './contracts'
import { example } from './fixture'
import { normalizeRow } from './files'
import { saveCheckpoint, type RawRow } from './storage'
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

export const adapter = {
  example: () => example,
  resolve: parseSource,
  validateKey: (key: string) => acquisitionWorker().run<boolean>('validate', { key }),
  lookup: (source: Source, key: string) => acquisitionWorker().run<Source>('resolve', { source, key }),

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
    let writeEnabled = request.persist
    let storageIssue: string | undefined
    let publishedAt = 0
    const batch = resume && request.persist ? [...saved.values()] : []
    const client = acquisitionWorker()
    const cancel = () => {
      if (acquisition === client) closeAcquisition()
      else client.close()
    }
    signal.addEventListener('abort', cancel, { once: true })
    const checkpoint = async (mode: 'replace' | 'recover' | 'update' = 'update') => {
      if (writeEnabled) {
        try {
          await saveCheckpoint({ request, complete: finished, expected, issue }, batch, mode, {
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
    }
    const publish = () => {
      publishedAt = performance.now()
      emit({ type: 'progress', collected: saved.size, expected })
      if (publishDataset && (saved.size || finished))
        emit({
          type: 'stage',
          stage: 'loaded',
          dataset: collectionDataset(request, [...saved.values()], !finished || !!issue, expected),
        })
      if (storageIssue) emit({ type: 'error', reason: storageIssue })
    }
    try {
      if (request.persist) {
        const mode = !resume ? 'replace' : failedInitialCheckpoints.has(saved) ? 'recover' : 'update'
        await checkpoint(mode)
      }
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
        const record = normalizeRow(row)
        if (
          (!request.since || (record.posted && record.posted >= request.since)) &&
          !saved.has(row.commentId)
        ) {
          saved.set(row.commentId, row)
          batch.push(row)
        }
        if (traversed % 5 === 0 || (saved.size === 1 && batch.length)) {
          await checkpoint()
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
      await checkpoint()
      if (finished && !signal.aborted) await client.run('closeCollection', null).catch(() => {})
      publish()
      if (issue) emit({ type: 'error', reason: [issue, storageIssue].filter(Boolean).join(' ') })
      if ((!finished || signal.aborted) && acquisition === client) closeAcquisition()
    }
    return { complete: finished, missing, expected, issue }
  },
}

export function collectionDataset(
  request: Collection,
  rows: RawRow[],
  partial: boolean,
  expected?: number,
): Dataset {
  const { source, scope, since } = request
  return {
    title: scope === source.kind ? source.title : source.docket,
    source: scope === source.kind ? source.url : `${official}/docket/${source.docket}`,
    description: [
      'Regulations.gov public records',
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
    },
  }
}
