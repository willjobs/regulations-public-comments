import type { Collection, Dataset } from './contracts'
import { parseSource } from './references'
import {
  commentExcerpt,
  mapAreaFilter,
  topicLabel,
  unassigned,
  type Category,
  type Filter,
} from './selectors'

export const views = ['Overview', 'Timeline', 'Repeated messages', 'Topics', 'Comments'] as const
const viewKeys = ['overview', 'timeline', 'repeats', 'topics', 'comments']
const categories: Category[] = ['date', 'topic', 'group', 'parent', 'organization', 'attachment', 'area']
const keys = [
  'data',
  'featured',
  'source',
  'scope',
  'limit',
  'since',
  'via',
  'view',
  'q',
  'mode',
  'sort',
  'collapse',
  'distinct',
  'message',
  'inspectGroup',
  'inspectTopic',
  'page',
  'groupPage',
  'topicPage',
  'dateField',
  'binWidth',
  'breakdown',
  'scale',
  'version',
  'format',
  'analysis',
  ...categories,
]

export const timelineDefaults = {
  field: 'posted' as 'posted' | 'received',
  width: 0,
  breakdown: 'repeat',
  share: false,
}

/** Analyses of every comment count comments by default. Other collections count messages. */
export function defaults(origin?: Dataset['origin'], wholeDocument = false) {
  return {
    view: 'Overview' as (typeof views)[number],
    filters: [] as Filter[],
    query: '',
    mode: (origin === 'synthetic' ? 'smart' : 'exact') as 'smart' | 'exact' | 'fts',
    sort: 'relevance',
    collapse: true,
    distinct: !wholeDocument,
    selection: undefined as string | undefined,
    inspectedGroupId: undefined as string | undefined,
    inspectedTopicId: undefined as string | undefined,
    page: 0,
    groupPage: 0,
    topicPage: 0,
    timeline: { ...timelineDefaults },
  }
}

type Selection = ReturnType<typeof defaults>

export function selectionParams(origin: Dataset['origin'], state: Selection, wholeDocument = false) {
  const params = new URLSearchParams()
  if (origin === 'synthetic' || origin === 'snapshot')
    params.set('data', origin === 'synthetic' ? 'example' : 'snapshot')
  const initial = defaults(origin, wholeDocument)
  if (state.view !== initial.view) params.set('view', viewKeys[views.indexOf(state.view)])
  for (const category of categories) {
    const filter = state.filters.find((item) => item.category === category)
    if (filter) params.set(category, filter.value)
  }
  if (state.query) params.set('q', state.query)
  if (state.mode !== (state.query ? initial.mode : 'exact')) params.set('mode', state.mode)
  if (state.sort !== initial.sort) params.set('sort', state.sort)
  if (!state.collapse) params.set('collapse', '0')
  if (state.distinct !== initial.distinct) params.set('distinct', state.distinct ? '1' : '0')
  if (state.selection) params.set('message', state.selection)
  if (state.inspectedGroupId) params.set('inspectGroup', state.inspectedGroupId)
  if (state.inspectedTopicId) params.set('inspectTopic', state.inspectedTopicId)
  if (state.page) params.set('page', String(state.page + 1))
  if (state.groupPage) params.set('groupPage', String(state.groupPage + 1))
  if (state.topicPage) params.set('topicPage', String(state.topicPage + 1))
  const { field, width, breakdown, share } = state.timeline
  const implicitField = params.get('date')?.startsWith('received/') ? 'received' : 'posted'
  if (field !== implicitField) params.set('dateField', field)
  if (width) params.set('binWidth', String(width))
  if (breakdown !== 'repeat') params.set('breakdown', breakdown)
  if (share) params.set('scale', 'share')
  return params
}

export function selectionUrl(params: URLSearchParams) {
  const url = new URL(location.href)
  for (const key of keys) url.searchParams.delete(key)
  for (const [key, value] of params) url.searchParams.set(key, value)
  return url
}

const dateRange = /^(posted|received)\/(\d{4}-\d{2}-\d{2})\/(\d{4}-\d{2}-\d{2})$/
const isoDate = (value: string) => {
  const time = Date.parse(value)
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value
}

export function invalidSelection(params: URLSearchParams) {
  const allowed = {
    view: viewKeys,
    mode: ['smart', 'exact', 'fts'],
    sort: ['relevance', 'newest', 'oldest'],
    attachment: ['yes', 'no'],
    dateField: ['posted', 'received'],
    binWidth: ['0', '1', '7', '30'],
    breakdown: ['repeat', 'group', 'topic'],
    scale: ['count', 'share'],
    distinct: ['0', '1'],
    collapse: ['0', '1'],
  }
  if (Object.entries(allowed).some(([key, values]) => params.has(key) && !values.includes(params.get(key)!)))
    return true
  const date = params.get('date')
  return !!date && !validDateRange(date)
}

function validDateRange(value: string) {
  const date = dateRange.exec(value)
  return date && isoDate(date[2]) && isoDate(date[3]) && date[2] <= date[3] ? date : undefined
}

export const analysisSelectionKeys = [
  'topic',
  'group',
  'message',
  'inspectTopic',
  'inspectGroup',
  'area',
] as const
export function analysisLevel(params: URLSearchParams) {
  if (['topic', 'inspectTopic', 'message', 'area'].some((key) => params.has(key))) return 'topics'
  if (params.has('group') || params.has('inspectGroup')) return 'groups'
}

export function analysisVersion(dataset: Dataset, level: NonNullable<ReturnType<typeof analysisLevel>>) {
  const content =
    level === 'topics'
      ? [dataset.messages, dataset.topics, dataset.projection]
      : dataset.messages
          .filter((message) => message.groupId)
          .map(({ representative, members, groupId }) => [representative, members, groupId])
  const text = JSON.stringify(content)
  let checksum = 2166136261
  for (let i = 0; i < text.length; i++) checksum = Math.imul(checksum ^ text.charCodeAt(i), 16777619)
  return `${level}-1-${(checksum >>> 0).toString(36)}`
}

export function readSelection(params: URLSearchParams, dataset: Dataset): Selection {
  const state = defaults(dataset.origin, !!dataset.fullAnalysis)
  state.view = views[viewKeys.indexOf(params.get('view') ?? '')] ?? state.view
  state.query = params.get('q') ?? ''
  if (!state.query) state.mode = 'exact'
  const mode = params.get('mode')
  if (mode === 'exact' || mode === 'smart' || mode === 'fts') state.mode = mode
  const sort = params.get('sort')
  if (sort === 'newest' || sort === 'oldest') state.sort = sort
  state.collapse = params.get('collapse') !== '0'
  if (params.has('distinct')) state.distinct = params.get('distinct') !== '0'
  state.selection = params.get('message') || undefined
  state.inspectedGroupId = params.get('inspectGroup') || undefined
  state.inspectedTopicId = params.get('inspectTopic') || undefined
  for (const key of ['page', 'groupPage', 'topicPage'] as const) {
    const value = Number(params.get(key))
    if (Number.isSafeInteger(value) && value > 0) state[key] = value - 1
  }
  for (const category of categories) {
    const value = params.get(category)
    if (!value) continue
    if (category === 'area') {
      const parts = value.split(',')
      if (parts.length !== 4 || parts.some((part) => !part.trim())) continue
      const [left, top, right, bottom] = parts.map(Number)
      if ([left, top, right, bottom].every(Number.isFinite) && left < right && top < bottom)
        state.filters.push(mapAreaFilter([left, top, right, bottom]))
      continue
    }
    let label = value
    switch (category) {
      case 'date': {
        const date = validDateRange(value)
        if (!date) continue
        const [, field, start, end] = date
        label = `${field === 'posted' ? 'Posted' : 'Received'} ${start}${start === end ? '' : ` to ${end}`}`
        break
      }
      case 'attachment':
        if (value !== 'yes' && value !== 'no') continue
        label = value === 'yes' ? 'Has attachments' : 'Zero attachments'
        break
      case 'topic':
        if (value === unassigned || dataset.topics.some((topic) => topic.id === value))
          label = topicLabel(dataset, value)
        break
      case 'group': {
        const representative = dataset.messages.find((message) => message.groupId === value)?.representative
        const excerpt = dataset.records.find((record) => record.id === representative)?.text
        label = `Group · ${commentExcerpt(excerpt ?? representative ?? value, 40)}`
        break
      }
    }
    state.filters.push({ category, value, label })
  }
  const breakdown = params.get('breakdown')
  const width = Number(params.get('binWidth'))
  const date = state.filters.find((filter) => filter.category === 'date')
  state.timeline = {
    field: (params.get('dateField') ?? date?.value.split('/')[0]) === 'received' ? 'received' : 'posted',
    width: [1, 7, 30].includes(width) ? width : 0,
    breakdown: breakdown === 'group' || breakdown === 'topic' ? breakdown : 'repeat',
    share: params.get('scale') === 'share',
  }
  return state
}

export type CollectionSpec = Pick<Collection, 'source' | 'scope' | 'limit' | 'since' | 'via'>

export function readCollectionSpec(params: URLSearchParams): CollectionSpec | undefined {
  if (params.get('data') !== 'live') return
  const sourceId = params.get('source') ?? ''
  const limit = Number(params.get('limit'))
  const since = params.get('since') ?? ''
  const scope = params.get('scope')
  if (!/^[a-z0-9-]+$/i.test(sourceId) || !Number.isInteger(limit) || limit < 1 || limit > 100000) return
  if (since && !/^\d{4}-\d{2}-\d{2}$/.test(since)) return
  if (scope !== 'docket' && scope !== 'document') return
  const via = params.get('via')
  if (via !== null && via !== 'api' && via !== 'mirror') return
  try {
    const source = parseSource(sourceId)
    if (scope === 'document' && source.kind !== 'document') return
    return { source, limit, since, scope, ...(via === 'mirror' ? { via } : {}) }
  } catch {
    return
  }
}

export function writeCollectionSpec(params: URLSearchParams, spec: CollectionSpec) {
  params.set('data', 'live')
  params.set('source', spec.scope === 'docket' ? spec.source.docket : spec.source.id)
  params.set('scope', spec.scope)
  params.set('limit', String(spec.limit))
  if (spec.since) params.set('since', spec.since)
  if (spec.via === 'mirror') params.set('via', spec.via)
  return params
}

export function sameCollection(first: CollectionSpec, second: CollectionSpec) {
  return (
    first.scope === second.scope &&
    (first.scope === 'docket'
      ? first.source.docket === second.source.docket
      : first.source.id === second.source.id) &&
    first.limit === second.limit &&
    first.since === second.since &&
    (first.via ?? 'api') === (second.via ?? 'api')
  )
}

// Identify the records and their order. Analysis updates reuse the same records array.
const versions = new WeakMap<Dataset['records'], string>()
export function datasetVersion(dataset: Dataset) {
  let version = versions.get(dataset.records)
  if (version) return version
  let checksum = 2166136261
  for (const record of dataset.records) {
    const content = JSON.stringify(record)
    for (let i = 0; i < content.length; i++) checksum = Math.imul(checksum ^ content.charCodeAt(i), 16777619)
  }
  version = `1-${dataset.records.length}-${(checksum >>> 0).toString(36)}`
  versions.set(dataset.records, version)
  return version
}
