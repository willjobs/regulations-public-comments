import { palette } from './colors'
import type { CommentRecord, Dataset, Message, StandoutWord, Topic } from './contracts'
import { WorkerClient } from './worker/client'
import { withoutSignatureMark } from './comment-text'

export interface Counts {
  submissions: number
  text_eligible: number
  repeated: number
  distinct_messages: number
  with_attachments: number
}

export interface SearchHit {
  record_id: string
  evidence: { text: string; start: number; end: number }
}

export interface DailyCounts {
  key: string | null
  counts: Counts
}

type Groups = {
  groups: { id: string; representative_id: string; record_ids: string[] }[]
  settings: unknown
  version: string
  words: StandoutWord[]
}

type Topics = {
  topics: Pick<Topic, 'id' | 'keywords' | 'name'>[]
  assignments: Record<string, string | null>
  projection: {
    method: string
    settings?: unknown
    points: { record_id: string; x: number; y: number }[]
  }
  settings: unknown
  version: string
  missing_embedding_ids: string[]
}

export function groupMessages(records: CommentRecord[], groups: Groups['groups']): Message[] {
  const grouped = new Set(groups.flatMap((group) => group.record_ids))
  return [
    ...groups.map((group) => ({
      representative: group.representative_id,
      groupId: group.id,
      members: group.record_ids,
    })),
    ...records
      .filter((record) => record.text && !grouped.has(record.id))
      .map((record) => ({ representative: record.id, members: [record.id] })),
  ]
}

function withTopics(dataset: Dataset, result: Topics): Dataset {
  const points = result.projection.points
  let x0 = Infinity,
    x1 = -Infinity,
    y0 = Infinity,
    y1 = -Infinity
  for (const { x, y } of points) {
    x0 = Math.min(x0, x)
    x1 = Math.max(x1, x)
    y0 = Math.min(y0, y)
    y1 = Math.max(y1, y)
  }
  const position = new Map(
    points.map(({ record_id, x, y }) => [
      record_id,
      [x0 === x1 ? 0.5 : (x - x0) / (x1 - x0), y0 === y1 ? 0.5 : 1 - (y - y0) / (y1 - y0)] as const,
    ]),
  )
  return {
    ...dataset,
    messages: dataset.messages.map((message) => ({
      ...message,
      topic: result.assignments[message.representative] ?? undefined,
      point:
        position.get(message.representative) ?? message.members.map((id) => position.get(id)).find(Boolean),
    })),
    topics: result.topics.map((topic, i) => ({ ...topic, color: palette[i % palette.length] })),
    projection: points.length ? (result.projection.method === 'umap' ? 'UMAP' : 'PCA') : undefined,
    provenance: {
      ...dataset.provenance,
      topics: { version: result.version, settings: result.settings },
      projection: { method: result.projection.method, settings: result.projection.settings },
      missingEmbeddings: result.missing_embedding_ids.length,
    },
  }
}

export const smartResultLimit = 100

export class AnalysisClient extends WorkerClient {
  load(dataset: Dataset, progress: (message: string) => void) {
    return this.run<Counts>(
      'load',
      dataset.records.map((record) => ({
        id: record.id,
        text: record.text && withoutSignatureMark(record.text),
        posted_at: record.posted,
        received_at: record.received,
        document_id: record.parent,
        docket_id: record.docket,
        attachment_count: record.attachmentCount,
      })),
      progress,
    )
  }

  async group(dataset: Dataset): Promise<Dataset> {
    const groups = await this.run<Groups>('groups', { title: dataset.title })
    return {
      ...dataset,
      messages: groupMessages(dataset.records, groups.groups),
      words: groups.words,
      provenance: {
        ...dataset.provenance,
        duplicates: { version: groups.version, settings: groups.settings },
      },
    }
  }

  embed(checkpointId: string | undefined, progress: (message: string) => void) {
    return this.run<{ manifest: unknown; skipped: number } | null>('semantic', checkpointId ?? null, progress)
  }

  async topics(dataset: Dataset, progress: (message: string) => void) {
    return withTopics(dataset, await this.run<Topics>('topics', null, progress))
  }

  query(query: string, mode: 'exact' | 'fts' | 'smart', ids: string[] | null, count: number) {
    return this.run<{ hits: SearchHit[] }>('query', {
      query,
      ids,
      smart: mode === 'smart',
      syntax: mode === 'exact' ? 'literal' : mode === 'fts' ? 'fts' : 'phrase',
      limit: mode === 'smart' ? Math.min(count, smartResultLimit) : count,
    })
  }

  summarize(ids: string[] | null) {
    return this.run<Counts>('stats', ids)
  }

  timeline(field: 'posted' | 'received', ids: string[] | null) {
    return this.run<DailyCounts[]>('timeline', { field: field + '_at', ids })
  }
}
