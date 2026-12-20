import type { Dataset, ExplorerAdapter, Source, Stage } from './contracts'
import { example } from './fixture'

export const docketPattern = /^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}-\d{4,}$/i
export const documentPattern = /^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}-\d{4,}-\d{4,}$/i
export const commentPattern = documentPattern
const official = 'https://www.regulations.gov'

function resolve(input: string): Source {
  let id = input.trim()
  let route: string | undefined
  if (id.includes('/') || id.includes(':')) {
    const url = new URL(id)
    if (![official, 'https://regulations.gov'].includes(url.origin) || url.username || url.password) {
      throw new Error('Use an HTTPS Regulations.gov docket or document URL.')
    }
    const match = /^\/(docket|document)\/([A-Za-z0-9-]+)\/?$/.exec(url.pathname)
    if (!match) throw new Error('Use a Regulations.gov docket or document URL.')
    route = match[1]
    id = match[2]
  }
  id = id.toUpperCase()
  const kind = documentPattern.test(id) ? 'document' : docketPattern.test(id) ? 'docket' : undefined
  if (!kind || (route && route !== kind))
    throw new Error('Enter a valid docket ID, document ID, or Regulations.gov URL.')
  return {
    id,
    kind,
    docket: kind === 'document' ? id.slice(0, id.lastIndexOf('-')) : id,
    title: `Preview for ${id}`,
    url: `${official}/${kind}/${id}`,
  }
}

function pause(signal: AbortSignal, ms: number) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    const cancel = () => {
      clearTimeout(timer)
      reject(signal.reason)
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel)
      resolve()
    }, ms)
    signal.addEventListener('abort', cancel, { once: true })
  })
}

export const adapter: ExplorerAdapter = {
  example: () => example,
  resolve,
  async validateKey(candidate) {
    await new Promise((resolve) => setTimeout(resolve, 250))
    return /^[A-Za-z0-9_-]{8,128}$/.test(candidate)
  },
  async collect(request, signal, emit, resumeAt = 0) {
    const records = example.records
      .filter(
        (record) =>
          (request.scope === 'docket' || record.parent === 'SAMPLE-WATER-0001') &&
          (!request.since || (record.posted && record.posted >= request.since)),
      )
      .slice(0, request.limit)
    const put = (stage: Stage, count: number, partial: boolean): Dataset => {
      const visible = records.slice(0, count)
      const ids = new Set(visible.map((record) => record.id))
      const advanced = ['groups', 'smart', 'topics'].includes(stage)
      const dataset: Dataset = {
        ...example,
        records: visible,
        title: request.source.title,
        source:
          request.scope === 'docket' ? `${official}/docket/${request.source.docket}` : request.source.url,
        description:
          'Simulated collection of synthetic drinking water comments. The source link opens the requested official record.',
        partial,
        messages: advanced
          ? example.messages.filter((message) => message.members.some((id) => ids.has(id)))
          : [],
        topics: stage === 'topics' ? example.topics : [],
        smartQueries: stage === 'smart' || stage === 'topics' ? example.smartQueries : {},
        projection: stage === 'topics' ? example.projection : undefined,
      }
      emit({ type: 'stage', stage, dataset })
      return dataset
    }
    let count = Math.min(resumeAt, records.length)
    while (count < records.length) {
      await pause(signal, 250)
      if (!count && request.scenario === 'offline') {
        emit({ type: 'error', reason: 'Simulated offline connection. Retry when connected.' })
        return
      }
      count = Math.min(count + 8, records.length)
      emit({ type: 'progress', collected: count, expected: records.length })
      if (count < records.length) put('browsing', count, true)
      if (count === 16 && count < records.length && request.scenario === 'rate-limit') {
        emit({
          type: 'error',
          reason: 'Simulated 429 rate limit. Resume to keep collecting.',
          dataset: put('browsing', count, true),
        })
        return
      }
    }
    put('loaded', count, false)
    for (const stage of ['browsing', 'groups', 'smart', 'topics'] as const) {
      await pause(signal, 420)
      if (stage === 'smart' && request.scenario === 'model-unavailable') {
        emit({
          type: 'error',
          reason: 'Simulated model unavailable. Keyword browsing is ready.',
          dataset: put('groups', count, false),
        })
        return
      }
      put(stage, count, false)
    }
  },
}
