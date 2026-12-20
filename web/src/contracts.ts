export interface CommentRecord {
  id: string
  title?: string
  text?: string
  posted?: string
  received?: string
  docket?: string
  parent?: string
  parentObject?: string
  organization?: string
  submitter?: string
  attachmentCount?: number
  attachmentLinks: string[]
  source?: string
}

export interface Message {
  representative: string
  groupId?: string
  members: string[]
  topic?: string
  point?: readonly [number, number]
}

export interface Topic {
  id: string
  keywords: string[]
  color: string
}

export interface Dataset {
  title: string
  description: string
  records: CommentRecord[]
  messages: Message[]
  topics: Topic[]
  smartQueries: Record<string, string[]>
  origin: 'synthetic' | 'import'
  snapshot?: string
  source?: string
  deadline?: string
  projection?: 'UMAP' | 'PCA' | 'Illustrative'
  partial?: boolean
}

export interface Source {
  id: string
  docket: string
  kind: 'docket' | 'document'
  title: string
  url: string
}

export interface Collection {
  source: Source
  scope: 'docket' | 'document'
  limit: number
  since: string
  scenario: 'normal' | 'offline' | 'rate-limit' | 'model-unavailable'
}

export type Stage = 'loaded' | 'browsing' | 'groups' | 'smart' | 'topics'
export type AdapterEvent =
  | { type: 'stage'; stage: Stage; dataset: Dataset }
  | { type: 'progress'; collected: number; expected: number }
  | { type: 'error'; reason: string; dataset?: Dataset }

export interface ExplorerAdapter {
  example(): Dataset
  resolve(input: string): Source
  validateKey(candidate: string): Promise<boolean>
  collect(
    request: Collection,
    signal: AbortSignal,
    emit: (event: AdapterEvent) => void,
    resumeAt?: number,
  ): Promise<void>
}
