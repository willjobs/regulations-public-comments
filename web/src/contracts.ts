export interface CommentRecord {
  id: string
  metadata?: Record<string, unknown>
  title?: string
  text?: string
  withdrawn?: boolean
  posted?: string
  received?: string
  docket?: string
  parent?: string
  parentObject?: string
  organization?: string
  submitter?: string
  attachmentCount?: number
  attachmentTextIncluded?: boolean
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
  /** Phrases from the comments, or a sentence they share in quotation marks. */
  name?: string
  color: string
  /** Comment IDs nearest the topic centre, when the snapshot records them. */
  examples?: string[]
}

export interface OfficialSummary {
  text: string
  url: string
}

export interface OfficialStatus {
  documentType: string
  commentEnd?: string
  laterRule?: { id: string; title: string; posted: string }
}

/** Exact published comments per posted date, sorted by date. */
export type PostedCounts = [date: string, count: number][]

export interface FullText {
  id: string
  text: string
  posted?: string
}

export interface FullGroup {
  id: string
  count: number
  share?: number
  firstPosted?: string
  lastPosted?: string
  /** A real comment, or the wording many letters share with no single comment behind it. */
  representative?: FullText | { sharedWording: true; text: string }
  /** Loaded record IDs that belong to this group. */
  shown?: string[]
}

export interface FullTopic {
  id: string
  keywords: string[]
  name?: string
  submissions: number
  messages: number
  examples?: { id: string; text: string }[]
}

/** Exact numbers over every comment on a document, when the loaded records are a sample of them. */
/** A term that is common here and rare in other dockets, with the comments that use it. */
export interface StandoutWord {
  term: string
  /** What to search for to find the term. */
  query: string
  count: number
}

export interface FullAnalysis {
  comments: number
  analyzed: number
  distinct: number
  repeated: number
  groupCount: number
  /** Comments counted but not loaded because their text contains contact details. */
  countedOnly?: number
  /** Comments that are only an attachment with no text that could be read. */
  attachmentOnly?: { submissions: number }
  /** Attachments whose text was analyzed, and those that could not be read. */
  attachmentText?: { submissions: number; files: number; unreadable: number }
  groups: FullGroup[]
  words?: StandoutWord[]
  topics: FullTopic[]
  unassigned: { submissions: number; messages: number }
  source: 'Mirrulations'
  collected: string
  verified?: string
  failed: number
  analysisSettings: Record<string, number | string>
}

export interface Dataset {
  fullAnalysis?: FullAnalysis
  title: string
  description: string
  officialSummary?: OfficialSummary
  officialStatus?: OfficialStatus
  postedCounts?: PostedCounts
  records: CommentRecord[]
  messages: Message[]
  words?: StandoutWord[]
  topics: Topic[]
  smartQueries: Record<string, string[]>
  origin: 'synthetic' | 'import' | 'live' | 'snapshot'
  snapshot?: string
  source?: string
  deadline?: string
  projection?: 'UMAP' | 'PCA' | 'Illustrative'
  partial?: boolean
  provenance?: Record<string, unknown>
  checkpointId?: string
}

export function includesAttachmentText(dataset?: Dataset | null): boolean {
  return Boolean(
    dataset?.fullAnalysis?.attachmentText?.submissions ||
    dataset?.provenance?.attachmentTextRecords ||
    dataset?.provenance?.attachmentTextPossible,
  )
}

export interface Source {
  id: string
  docket: string
  kind: 'docket' | 'document'
  title: string
  url: string
  officialSummary?: OfficialSummary
}

export interface Collection {
  source: Source
  scope: 'docket' | 'document'
  limit: number
  since: string
  id: string
  persist: boolean
  startedAt?: string
  preview?: boolean
  /** Where the records come from. Absent means the official API. */
  via?: 'api' | 'mirror'
}

/** What a check against the official API changed. */
export interface OfficialCheck {
  on: string
  added: number
  updated: number
  removed: number
  withdrawn: number
  /** Comments that could not be compared or fetched, and were kept as they were. */
  unchecked: number
  /** More comments were loaded from the archive after the check, so it covers only some. */
  beforeMore?: boolean
}

/** How far a load from the Mirrulations archive has read. Saved with its checkpoint. */
export interface MirrorProgress {
  /** Digest of the archive listing that the first run read. */
  fingerprint?: string
  /** Newest archive time, in milliseconds, whose additions have been read. */
  seen?: number
  verified?: OfficialCheck
  /** Comments the archive holds for the docket. */
  archived: number
  /** The newest date on which a file was archived. */
  updated?: string
  /** Comments read or skipped, in sample order. */
  checked: number
  withdrawn: number
  /** Files fetched so far. A comment can have several copies. */
  files: number
  /** IDs of comments the archive marks as ones it failed to fetch. */
  unavailable: string[]
  /** IDs of comments whose files can never be read. */
  damaged: string[]
  /** Comments that failed for a passing reason and are tried again on resume. */
  retry: string[]
  /** The sample-order digest of the last checked comment. */
  after: string
}

export type Stage = 'loaded' | 'browsing' | 'groups' | 'smart' | 'topics'
export type AdapterEvent =
  | { type: 'stage'; stage: Stage; dataset: Dataset }
  | { type: 'progress'; collected: number; expected?: number; mirror?: MirrorProgress }
  | { type: 'activity'; message: string }
  | { type: 'error'; reason: string }
