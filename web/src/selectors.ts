import { formatCommentText, withoutSignatureMark } from './comment-text'
import { topicLabels } from './topic-labels'
import type { CommentRecord, Dataset, Message } from './contracts'

export type Category = 'date' | 'topic' | 'group' | 'parent' | 'organization' | 'attachment' | 'area'
export type MapArea = [left: number, top: number, right: number, bottom: number]
export type Filter =
  | { category: Exclude<Category, 'area'>; value: string; label: string }
  | { category: 'area'; value: string; label: string; bounds: MapArea }
export type DateField = 'posted' | 'received'
export const unassigned = 'unassigned'
const normalizedText = new WeakMap<CommentRecord, { text: string; normalized: string; encoded?: string }>()

export function indexMessages(messages: Message[]) {
  return new Map(messages.flatMap((message) => message.members.map((id) => [id, message] as const)))
}

export function groupResults(records: CommentRecord[], index: Map<string, Message>) {
  const groups = new Map<string, CommentRecord[]>()
  for (const record of records) {
    const id = index.get(record.id)?.representative ?? record.id
    const members = groups.get(id)
    if (members) members.push(record)
    else groups.set(id, [record])
  }
  return [...groups.values()]
}

export function inMapArea(point: Message['point'], [left, top, right, bottom]: MapArea) {
  return !!point && point[0] >= left && point[0] <= right && point[1] >= top && point[1] <= bottom
}

export function mapAreaFilter(bounds: MapArea): Filter {
  return { category: 'area', value: bounds.join(','), label: 'Topic map area', bounds }
}

export function matches(record: CommentRecord, filters: Filter[], index: Map<string, Message>) {
  const message = index.get(record.id)
  return filters.every((filter) => {
    switch (filter.category) {
      case 'area':
        return inMapArea(message?.point, filter.bounds)
      case 'topic':
        return !!record.text && (message?.topic ?? unassigned) === filter.value
      case 'group':
        return message?.groupId === filter.value
      case 'parent':
        return record.parent === filter.value
      case 'organization':
        return record.organization === filter.value
      case 'attachment':
        return filter.value === 'yes' ? (record.attachmentCount ?? 0) > 0 : record.attachmentCount === 0
      case 'date': {
        const [field, start, end] = filter.value.split('/')
        const value = record[field as DateField]
        return !!value && value >= start && value <= end
      }
    }
  })
}

export function search(dataset: Dataset, records: CommentRecord[], mode: 'smart' | 'exact', query: string) {
  const needle = query.trim().toLocaleLowerCase()
  if (!needle) return records
  if (mode === 'exact') {
    return records.filter((record) => {
      if (!record.text) return false
      let cached = normalizedText.get(record)
      if (cached?.text !== record.text) {
        const submitted = withoutSignatureMark(record.text)
        const formatted = formatCommentText(submitted)
        cached = {
          text: record.text,
          normalized: formatted.toLocaleLowerCase(),
          encoded: formatted === submitted ? undefined : submitted.toLocaleLowerCase(),
        }
        normalizedText.set(record, cached)
      }
      return cached.normalized.includes(needle) || !!cached.encoded?.includes(needle)
    })
  }
  const byId = new Map(records.map((record) => [record.id, record]))
  return (Object.hasOwn(dataset.smartQueries, needle) ? dataset.smartQueries[needle] : []).flatMap(
    (id) => byId.get(id) ?? [],
  )
}

export function countUnits(records: CommentRecord[], index: Map<string, Message>, distinct: boolean) {
  return new Set(
    records
      .filter((record) => record.text)
      .map((record) => (distinct ? (index.get(record.id)?.representative ?? record.id) : record.id)),
  ).size
}

/** Choose a comment with text at random, avoiding the previous choice when there is another. */
export function pickRandom(records: CommentRecord[], previous?: string, random = Math.random) {
  const readable = records.filter((record) => record.text)
  const others = readable.filter((record) => record.id !== previous)
  const pool = others.length ? others : readable
  return pool[Math.floor(random() * pool.length)]
}

/** The largest groups, when a few texts make up much of the collection. */
export function dominantTexts(counts: number[], total: number) {
  const largest = [...counts]
    .sort((a, b) => b - a)
    .slice(0, 3)
    .filter((count) => count >= 0.05 * total)
  const matching = largest.reduce((sum, count) => sum + count, 0)
  return total >= 20 && matching >= 0.25 * total ? { matching, texts: largest.length } : undefined
}

/** A whole percentage that calls only all of them 100%. */
export function wholePercent(part: number, total: number) {
  const rounded = Math.round((100 * part) / total)
  return rounded === 100 && part < total ? 99 : rounded
}

export const textCount = (texts: number) =>
  ['a single text', 'one of two texts', 'one of three texts'][texts - 1]

export function percent(part: number, total: number) {
  return total ? Math.round((1000 * part) / total) / 10 : 0
}

export function topicLabel(dataset: Dataset, id: string) {
  return topicLabels(dataset.topics).get(id) ?? 'No clear topic'
}

/** Shorten at the last word break, unless one unbroken run takes most of the length. */
export function clip(text: string, length = 140) {
  if (text.length <= length) return text
  const cut = text.slice(0, length + 1).search(/\s+\S*$/)
  return text.slice(0, cut > length / 2 ? cut : length).trimEnd() + '…'
}

export function commentExcerpt(text: string, length?: number) {
  return clip(withoutSignatureMark(formatCommentText(text)), length)
}
