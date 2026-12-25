import type { Dataset } from './contracts'

export const snapshotFilename = 'example.json'

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

const date = (value: unknown) =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}$/.test(value) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 10) === value
const id = (value: unknown): value is string => typeof value === 'string' && /^[A-Z0-9-]+$/.test(value)
// Repeated here because the Vite config imports this module directly.
const documentId = /^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}-\d{4,}$/
const keys = (value: Record<string, unknown>, allowed: string[]) =>
  Object.keys(value).every((key) => allowed.includes(key))

function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max
}

function provenance(value: unknown, records: number): boolean {
  return (
    object(value) &&
    keys(value, [
      'scope',
      'recordLimit',
      'sourceTotal',
      'truncated',
      'excludedWithdrawalStatus',
      'excludedContactPatterns',
      'analysisFingerprint',
      'embeddingRevision',
      'passageCount',
      'projectionSeed',
      'topicSeed',
      'attachmentTextRecords',
      'sampling',
    ]) &&
    (value.sampling === undefined || (value.sampling === 'random' && value.sourceTotal !== undefined)) &&
    value.scope === 'document' &&
    integer(value.recordLimit, records, 500) &&
    (value.sourceTotal === undefined ||
      (integer(value.sourceTotal, records, Number.MAX_SAFE_INTEGER) &&
        value.sourceTotal >= Number(value.recordLimit))) &&
    typeof value.truncated === 'boolean' &&
    integer(value.excludedWithdrawalStatus, 0, value.recordLimit - records) &&
    integer(value.excludedContactPatterns, 0, value.recordLimit - records - value.excludedWithdrawalStatus) &&
    typeof value.analysisFingerprint === 'string' &&
    /^analysis-1:[a-f0-9]{64}$/.test(value.analysisFingerprint) &&
    typeof value.embeddingRevision === 'string' &&
    /^[a-f0-9]{40}$/.test(value.embeddingRevision) &&
    integer(value.passageCount, 1, Number.MAX_SAFE_INTEGER) &&
    integer(value.projectionSeed, 0, 2 ** 32 - 1) &&
    integer(value.topicSeed, 0, 2 ** 32 - 1) &&
    (value.attachmentTextRecords === undefined || integer(value.attachmentTextRecords, 1, records))
  )
}

function postedCounts(value: unknown, total: unknown): boolean {
  if (!Array.isArray(value) || typeof total !== 'number') return false
  let previous = ''
  let sum = 0
  for (const pair of value) {
    if (!Array.isArray(pair) || pair.length !== 2) return false
    const [day, count] = pair as unknown[]
    if (!date(day) || (day as string) <= previous || !integer(count, 1, total)) return false
    previous = day as string
    sum += count
  }
  return sum === total
}

function officialStatus(value: unknown, docket: string): boolean {
  if (
    !object(value) ||
    !keys(value, ['documentType', 'commentEnd', 'laterRule']) ||
    !text(value.documentType) ||
    value.documentType.length > 100 ||
    (value.commentEnd !== undefined && !date(value.commentEnd))
  )
    return false
  const rule = value.laterRule
  if (rule === undefined) return true
  return (
    object(rule) &&
    keys(rule, ['id', 'title', 'posted']) &&
    typeof rule.id === 'string' &&
    documentId.test(rule.id) &&
    rule.id.startsWith(`${docket}-`) &&
    text(rule.title) &&
    rule.title.length <= 500 &&
    date(rule.posted)
  )
}

export function readSnapshot(value: unknown): Dataset {
  const invalid = () => {
    throw new Error('Invalid Explorer snapshot (expected schema 1).')
  }
  if (
    !object(value) ||
    !keys(value, ['schemaVersion', 'dataset']) ||
    value.schemaVersion !== 1 ||
    !object(value.dataset)
  )
    return invalid()
  const dataset = value.dataset
  if (
    !keys(dataset, [
      'origin',
      'title',
      'description',
      'officialSummary',
      'officialStatus',
      'postedCounts',
      'snapshot',
      'source',
      'partial',
      'projection',
      'records',
      'messages',
      'topics',
      'smartQueries',
      'provenance',
    ]) ||
    dataset.origin !== 'snapshot' ||
    !text(dataset.title) ||
    !text(dataset.description) ||
    !date(dataset.snapshot) ||
    dataset.partial !== true ||
    !text(dataset.source) ||
    !/^https:\/\/www\.regulations\.gov\/document\/[A-Z0-9-]+$/.test(dataset.source) ||
    (dataset.projection !== 'UMAP' && dataset.projection !== 'PCA') ||
    !Array.isArray(dataset.records) ||
    dataset.records.length < 1 ||
    dataset.records.length > 500 ||
    !Array.isArray(dataset.messages) ||
    !Array.isArray(dataset.topics) ||
    !object(dataset.smartQueries) ||
    Object.keys(dataset.smartQueries).length ||
    !provenance(dataset.provenance, dataset.records.length)
  )
    return invalid()

  if (dataset.officialSummary !== undefined) {
    const summary = dataset.officialSummary
    const docketUrl = dataset.source.replace('/document/', '/docket/').replace(/-\d+$/, '')
    if (
      !object(summary) ||
      !keys(summary, ['text', 'url']) ||
      !text(summary.text) ||
      summary.text.length > 4800 ||
      (summary.url !== dataset.source && summary.url !== docketUrl)
    )
      return invalid()
  }

  const parent = dataset.source.split('/').at(-1)!
  if (
    (dataset.postedCounts !== undefined &&
      !postedCounts(dataset.postedCounts, (dataset.provenance as Record<string, unknown>).sourceTotal)) ||
    (dataset.officialStatus !== undefined &&
      !officialStatus(dataset.officialStatus, parent.slice(0, parent.lastIndexOf('-'))))
  )
    return invalid()
  const recordIds = new Set<string>()
  const eligible = new Set<string>()
  let attachmentFlags = 0
  let attachmentRecords = 0
  for (const record of dataset.records) {
    if (
      !object(record) ||
      !keys(record, [
        'id',
        'text',
        'posted',
        'received',
        'parent',
        'docket',
        'attachmentCount',
        'attachmentTextIncluded',
        'attachmentLinks',
        'source',
      ]) ||
      !id(record.id) ||
      recordIds.has(record.id) ||
      record.parent !== parent ||
      record.docket !== parent.slice(0, parent.lastIndexOf('-')) ||
      record.source !== `https://www.regulations.gov/comment/${record.id}` ||
      (record.text !== undefined && !text(record.text)) ||
      (record.posted !== undefined && !date(record.posted)) ||
      (record.received !== undefined && !date(record.received)) ||
      (record.attachmentCount !== undefined &&
        (typeof record.attachmentCount !== 'number' ||
          !Number.isSafeInteger(record.attachmentCount) ||
          record.attachmentCount < 0)) ||
      (record.attachmentTextIncluded !== undefined &&
        (typeof record.attachmentTextIncluded !== 'boolean' ||
          (record.attachmentTextIncluded && !text(record.text)))) ||
      !Array.isArray(record.attachmentLinks) ||
      record.attachmentLinks.length
    )
      return invalid()
    recordIds.add(record.id)
    if (record.text) eligible.add(record.id)
    if (record.attachmentTextIncluded !== undefined) attachmentFlags++
    if (record.attachmentTextIncluded) attachmentRecords++
  }
  if (
    attachmentFlags &&
    (!object(dataset.provenance) || attachmentRecords !== (dataset.provenance.attachmentTextRecords ?? 0))
  )
    return invalid()

  const topics = new Set<string>()
  for (const topic of dataset.topics) {
    if (
      !object(topic) ||
      !keys(topic, ['id', 'keywords', 'color', 'examples']) ||
      !text(topic.id) ||
      topics.has(topic.id) ||
      !Array.isArray(topic.keywords) ||
      !topic.keywords.length ||
      !topic.keywords.every(text) ||
      typeof topic.color !== 'string' ||
      !/^#[0-9a-f]{6}$/i.test(topic.color)
    )
      return invalid()
    topics.add(topic.id)
  }

  const usedTopics = new Set<string>()
  const groupIds = new Set<string>()
  let hasPoints = false
  for (const message of dataset.messages) {
    if (
      !object(message) ||
      !keys(message, ['representative', 'groupId', 'members', 'topic', 'point']) ||
      !id(message.representative) ||
      !Array.isArray(message.members) ||
      !message.members.includes(message.representative) ||
      (message.topic !== undefined && (!text(message.topic) || !topics.has(message.topic))) ||
      (message.point !== undefined &&
        (!Array.isArray(message.point) ||
          message.point.length !== 2 ||
          !message.point.every((v) => typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1)))
    )
      return invalid()
    if (message.members.length > 1) {
      if (!text(message.groupId) || groupIds.has(message.groupId)) return invalid()
      groupIds.add(message.groupId)
    } else if (message.groupId !== undefined) return invalid()
    for (const member of message.members) {
      if (!eligible.delete(member)) return invalid()
    }
    if (typeof message.topic === 'string') usedTopics.add(message.topic)
    if (message.point) hasPoints = true
  }
  if (eligible.size || usedTopics.size !== topics.size || !hasPoints) return invalid()

  // Examples must be representatives that the snapshot assigns to the same topic.
  const assigned = new Map(
    (dataset.messages as { representative: string; topic?: string }[]).map((message) => [
      message.representative,
      message.topic,
    ]),
  )
  for (const topic of dataset.topics as { id: string; examples?: unknown }[]) {
    const examples = topic.examples
    if (
      examples !== undefined &&
      (!Array.isArray(examples) ||
        examples.length < 1 ||
        examples.length > 3 ||
        new Set(examples).size !== examples.length ||
        !examples.every((example) => id(example) && assigned.get(example) === topic.id))
    )
      return invalid()
  }

  return dataset as unknown as Dataset
}
