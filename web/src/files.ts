import Papa from 'papaparse'
import type { CommentRecord, Dataset, Message } from './contracts'
import { commentPattern } from './references'

type Row = Record<string, unknown>
const isRow = (value: unknown): value is Row => !!value && typeof value === 'object' && !Array.isArray(value)
const key = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/g, '')
const ids = ['commentid', 'id', 'trackingnumber']
const isTrue = (value: unknown) =>
  value === true || (typeof value === 'string' && /^true$/i.test(value.trim()))
const field = (row: Row, ...names: string[]) => {
  for (const name of names) {
    const value = row[name]
    if (value == null || value === '') continue
    if (typeof value !== 'string') throw new Error(`Invalid value for ${name}.`)
    if (value.trim()) return value
  }
}
function date(value?: string) {
  if (!value) return
  const day = value.slice(0, 10)
  const calendar = new Date(day)
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(day) ||
    !Number.isFinite(+calendar) ||
    calendar.toISOString().slice(0, 10) !== day
  ) {
    throw new Error('Invalid comment date. Use an ISO date.')
  }
  if (value.length === 10) return day
  const timestamp = value.replace(' ', 'T')
  const utc = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(timestamp) ? timestamp : timestamp + 'Z')
  if (!Number.isFinite(+utc)) throw new Error('Invalid comment timestamp. Use an ISO timestamp.')
  return utc.toISOString().slice(0, 10)
}

function attachmentUrl(value: unknown): value is string {
  if (typeof value !== 'string') return false
  try {
    const url = new URL(value)
    return (
      [
        'https://www.regulations.gov',
        'https://regulations.gov',
        'https://downloads.regulations.gov',
      ].includes(url.origin) &&
      !url.username &&
      !url.password
    )
  } catch {
    return false
  }
}

function attachmentFormats(attachment: unknown): unknown[] {
  if (!isRow(attachment)) return []
  const fields = isRow(attachment.attributes) ? attachment.attributes : attachment
  return Array.isArray(fields.fileFormats)
    ? fields.fileFormats.map((format) => (isRow(format) ? format.fileUrl : undefined))
    : []
}

function originalMetadata(entry: Row) {
  const metadata = entry.metadata ?? entry.source_fields ?? entry.sourceFields
  if (isRow(metadata)) return metadata
  const serialized = typeof metadata === 'string' && entry.exportscope ? metadata : undefined
  const raw = serialized || entry.rawAttributes || entry.rawattributes
  if (typeof raw !== 'string' || !raw.trim()) return
  const decoded: unknown = JSON.parse(raw)
  if (!isRow(decoded)) throw new Error('Original comment metadata must be an object.')
  return decoded
}

function parseRow(entry: Row, includedAttachments: Map<string, Row>): CommentRecord | undefined {
  const row = Object.fromEntries(
    Object.entries({
      ...entry,
      ...(isRow(entry.attributes) ? entry.attributes : {}),
    }).map(([name, value]) => [key(name), value]),
  )
  const id = field(row, ...ids)?.trim()
  if (!id) return
  const attachments: unknown =
    typeof row.attachments === 'string' && row.attachments.trim()
      ? JSON.parse(row.attachments)
      : row.attachments
  if (
    attachments != null &&
    attachments !== '' &&
    !Array.isArray(attachments) &&
    typeof attachments !== 'number'
  )
    throw new Error('Invalid attachments list or count.')
  const relationship = isRow(entry.relationships) ? entry.relationships.attachments : undefined
  const linkage = isRow(relationship) && Array.isArray(relationship.data) ? relationship.data : undefined
  const linkedIds = new Set<string>()
  for (const resource of linkage ?? []) {
    if (isRow(resource) && resource.type === 'attachments' && typeof resource.id === 'string') {
      linkedIds.add(resource.id)
    }
  }
  const rawLinks = row.attachmentlinks ?? row.attachmenturls
  if (rawLinks != null && typeof rawLinks !== 'string' && !Array.isArray(rawLinks))
    throw new Error('Invalid attachment links.')
  const attachmentLinks = [
    ...new Set(
      [
        ...(Array.isArray(rawLinks) ? rawLinks : typeof rawLinks === 'string' ? rawLinks.split('|') : []),
        ...(Array.isArray(attachments) ? attachments.flatMap(attachmentFormats) : []),
        ...Array.from(linkedIds).flatMap((id) => attachmentFormats(includedAttachments.get(id))),
      ].filter(attachmentUrl),
    ),
  ]
  const suppliedCount = row.attachmentcount ?? (typeof attachments === 'number' ? attachments : undefined)
  const attachmentCount =
    suppliedCount != null && suppliedCount !== ''
      ? Number(suppliedCount)
      : linkage
        ? linkedIds.size
        : Array.isArray(attachments)
          ? attachments.length
          : attachmentLinks.length || undefined
  if (
    attachmentCount !== undefined &&
    (!Number.isSafeInteger(attachmentCount) || attachmentCount < 0 || typeof suppliedCount === 'boolean')
  ) {
    throw new Error('Attachment count must be a nonnegative integer.')
  }
  const text = field(row, 'comment', 'commenttext', 'text')
  const attachmentText = row.attachmenttextincluded
  const attachmentTextIncluded =
    typeof attachmentText === 'boolean' ||
    (typeof attachmentText === 'string' && /^(?:true|false)$/i.test(attachmentText.trim()))
      ? Boolean(text && isTrue(attachmentText))
      : undefined
  return {
    id,
    metadata: originalMetadata(entry),
    title: field(row, 'title'),
    text,
    attachmentTextIncluded,
    withdrawn: isTrue(row.withdrawn) ? true : undefined,
    posted: date(field(row, 'posteddate', 'postedat', 'posted')),
    received: date(field(row, 'receiveddate', 'received', 'receivedate', 'receivedat')),
    docket: field(row, 'docketid', 'docket'),
    parent: field(row, 'commentondocumentid', 'documentid', 'parent', 'parentdocumentid'),
    parentObject: field(row, 'commenton', 'documentobjectid', 'parentobject'),
    organization: field(row, 'organization', 'organizationname'),
    submitter:
      field(row, 'submitter', 'submittername', 'author') ??
      ([field(row, 'firstname'), field(row, 'lastname')].filter(Boolean).join(' ') || undefined),
    attachmentCount,
    attachmentLinks,
    source: commentPattern.test(id) ? `https://www.regulations.gov/comment/${id}` : undefined,
  }
}

const normalizedRows = new WeakMap<Row, CommentRecord>()

export function normalizeRow(row: Row): CommentRecord {
  const cached = normalizedRows.get(row)
  if (cached) return cached
  const record = parseRow(row, new Map())
  if (!record) throw new Error('Regulations.gov returned a comment without an ID.')
  const normalized = {
    ...record,
    source: `https://www.regulations.gov/comment/${encodeURIComponent(record.id)}`,
    metadata: row,
  }
  normalizedRows.set(row, normalized)
  return normalized
}

function importedAttachmentHint(row: Row): boolean {
  if (!['all', 'selection', 'search'].includes(String(row.exportScope ?? row.exportscope))) return false
  try {
    const value: unknown = typeof row.provenance === 'string' ? JSON.parse(row.provenance) : row.provenance
    return (
      isRow(value) &&
      (value.attachmentTextPossible === true ||
        (typeof value.attachmentTextRecords === 'number' &&
          Number.isSafeInteger(value.attachmentTextRecords) &&
          value.attachmentTextRecords > 0))
    )
  } catch {
    return false
  }
}

export function parseImport(name: string, data: string) {
  let rows: unknown[]
  let partial = false
  const includedAttachments = new Map<string, Row>()
  if (/\.csv$/i.test(name)) {
    const parsed = Papa.parse<Row>(data, { header: true, skipEmptyLines: 'greedy', transformHeader: key })
    if (parsed.errors.length) throw new Error(parsed.errors[0].message)
    if (!parsed.meta.fields?.some((column) => ids.includes(column)))
      throw new Error('CSV needs a Comment ID column.')
    rows = parsed.data
  } else if (/\.json$/i.test(name)) {
    const value: unknown = JSON.parse(data)
    const envelope = isRow(value) && isRow(value.dataset) ? value.dataset : value
    if (isRow(envelope) && envelope.schema_version !== undefined && envelope.schema_version !== '1.0') {
      throw new Error('Unsupported analytics dataset schema version.')
    }
    partial = isRow(envelope) && envelope.status === 'partial'
    if (isRow(envelope) && Array.isArray(envelope.included)) {
      for (const resource of envelope.included) {
        if (isRow(resource) && resource.type === 'attachments' && typeof resource.id === 'string') {
          includedAttachments.set(resource.id, resource)
        }
      }
    }
    const payload =
      isRow(envelope) && envelope.type !== 'comments' ? (envelope.data ?? envelope.comments) : envelope
    const entries = isRow(payload) && payload.type === 'comments' ? [payload] : payload
    if (!Array.isArray(entries)) throw new Error('JSON needs a comment array or a data/comments array.')
    rows = entries
  } else {
    throw new Error('Choose a CSV or JSON file.')
  }
  const records = new Map<string, CommentRecord>()
  let missing = 0
  let duplicates = 0
  let attachmentTextPossible = false
  for (const entry of rows) {
    if (!isRow(entry)) throw new Error('Each comment must be an object.')
    if (entry.type !== undefined && entry.type !== 'comments') throw new Error('Expected comment resources.')
    partial ||= isTrue(entry.partial)
    const record = parseRow(entry, includedAttachments)
    if (!record) {
      missing++
      continue
    }
    attachmentTextPossible ||= Boolean(
      record.text && record.attachmentTextIncluded === undefined && importedAttachmentHint(entry),
    )
    const { id, attachmentLinks } = record
    const previous = records.get(id)
    if (previous) {
      duplicates++
      // Detail rows can supply text and metadata absent in a header row.
      records.set(id, {
        ...previous,
        ...Object.fromEntries(Object.entries(record).filter(([, value]) => value !== undefined)),
        attachmentLinks: [...new Set([...previous.attachmentLinks, ...attachmentLinks])],
        attachmentTextIncluded: record.text ? record.attachmentTextIncluded : previous.attachmentTextIncluded,
      })
    } else records.set(id, record)
  }
  if (rows.length && !records.size) throw new Error(`No usable comment IDs in ${missing} rows.`)
  const result = [...records.values()]
  const attachmentTextRecords = result.filter((record) => record.attachmentTextIncluded).length
  const textDescription =
    attachmentTextRecords || attachmentTextPossible
      ? 'Includes attachment-derived text'
      : result.some((record) => record.text)
        ? 'Inline text available'
        : 'Metadata only'
  const dataset: Dataset = {
    title: name,
    description: `Local import · ${textDescription} · ${missing} missing IDs skipped · ${duplicates} duplicate rows merged`,
    records: result,
    partial,
    origin: 'import',
    provenance: {
      import: name,
      missingIds: missing,
      duplicatesMerged: duplicates,
      ...(attachmentTextRecords ? { attachmentTextRecords } : {}),
      ...(attachmentTextPossible ? { attachmentTextPossible } : {}),
    },
    topics: [],
    messages: [],
    smartQueries: {},
  }
  return dataset
}

export interface ExportContext {
  index: Map<string, Message>
  provenance?: Record<string, unknown>
  scope: 'selection' | 'all' | 'search'
  partial: boolean
}

export function exportRows(records: CommentRecord[], context?: ExportContext) {
  const includeAttachmentText = records.some((record) => record.attachmentTextIncluded !== undefined)
  const fields = [
    'commentId',
    'title',
    'comment',
    'postedDate',
    'receiveDate',
    'docketId',
    'commentOnDocumentId',
    'commentOn',
    'organization',
    'submitter',
    'attachmentCount',
    'attachmentLinks',
    ...(includeAttachmentText ? ['attachmentTextIncluded'] : []),
    'withdrawn',
    ...(context
      ? ['sourceUrl', 'groupId', 'topicId', 'exportScope', 'partial', 'provenance', 'metadata']
      : []),
  ]
  const data = records.map((record) => [
    record.id,
    record.title,
    record.text,
    record.posted,
    record.received,
    record.docket,
    record.parent,
    record.parentObject,
    record.organization,
    record.submitter,
    record.attachmentCount,
    record.attachmentLinks.join('|'),
    ...(includeAttachmentText ? [record.attachmentTextIncluded] : []),
    record.withdrawn,
    ...(context
      ? [
          record.source,
          context.index.get(record.id)?.groupId,
          context.index.get(record.id)?.topic,
          context.scope,
          context.partial,
          context.provenance,
          record.metadata,
        ]
      : []),
  ])
  return { fields, data }
}

export function encodeExport(records: CommentRecord[], format: 'csv' | 'json', context?: ExportContext) {
  const { fields, data } = exportRows(records, context)
  return format === 'csv'
    ? Papa.unparse(
        {
          fields,
          data: data.map((row) =>
            row.map((value) => (value && typeof value === 'object' ? JSON.stringify(value) : value)),
          ),
        },
        { escapeFormulae: /^[\s\uFEFF]*[=+\-@]|^[\t\r\n]/ },
      )
    : JSON.stringify(
        data.map((row) => Object.fromEntries(fields.map((column, index) => [column, row[index]]))),
        null,
        2,
      )
}

export function exportBlob(encoded: string, format: 'csv' | 'json') {
  return new Blob([encoded], {
    type: format === 'csv' ? 'text/csv;charset=utf-8' : 'application/json',
  })
}

export function download(
  blob: Blob,
  format: 'csv' | 'json',
  scope: 'selection' | 'all' | 'search',
  partial: boolean,
) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `public-comments-${scope}${partial ? '-partial' : ''}.${format}`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
