<script lang="ts">
  import { dateFilterLabel, formatDay, readableDates } from './docket'
  import { fullTopicColor, neutral } from './colors'
  import { onDestroy, onMount, tick, untrack, setContext } from 'svelte'
  import { SvelteMap, SvelteURLSearchParams } from 'svelte/reactivity'
  import { adapter, closeAcquisition, collectionDataset, demoLimit } from './adapter'
  import { archiveChanged, clearListings, listComments, unreadableCount, withoutLoaded } from './mirror'
  import CheckPanel from './CheckPanel.svelte'
  import SourceChoice from './SourceChoice.svelte'
  import SuccessMessage from './SuccessMessage.svelte'
  import { describeCheck, requestsPerHour } from './check'
  import { AnalysisClient, type Counts, type SearchHit } from './analysis'
  import { clearCheckpoint, loadCheckpoint, saveCheckpoint, type Checkpoint, type RawRow } from './storage'
  import type {
    AdapterEvent,
    Collection,
    CommentRecord,
    Dataset,
    Message,
    MirrorProgress,
    OfficialCheck,
    Source,
    Stage,
  } from './contracts'
  import { download, exportBlob, exportRows } from './files'
  import Discovery from './Discovery.svelte'
  import Icon from './Icon.svelte'
  import DocketSummary from './DocketSummary.svelte'
  import DocketFacts from './DocketFacts.svelte'
  import QuoteCard from './QuoteCard.svelte'
  import TopicSearch from './TopicSearch.svelte'
  import FullTopics from './FullTopics.svelte'
  import FullWording from './FullWording.svelte'
  import { distinctExcerpts, excerpt as quote, excerptContext } from './excerpt'
  import { comments, excludedNote, fullCoverage, fullFindings, fullTopicLabels, share } from './full'
  import { hasCachedSearch, isReference, normalizeTerm } from './search'
  import Variations from './Variations.svelte'
  import { topicLabels } from './topic-labels'
  import { selectQuotes } from './quotes'
  import ActivityPreview from './ActivityPreview.svelte'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import { includesAttachmentText as datasetIncludesAttachmentText } from './contracts'
  import { summarizeFindings, type Finding } from './findings'
  import { loadFeatured, loadPublishedSnapshot } from './discovery'
  import {
    publishedCoverage,
    sampleKind,
    snapshotSourceTotal,
    attachmentNote,
    attachmentsOutside,
  } from './coverage'
  import {
    countUnits,
    groupResults,
    indexMessages,
    matches,
    mapAreaFilter,
    percent,
    pickRandom,
    search,
    topicLabel,
    unassigned,
  } from './selectors'
  import type { Category, Filter, MapArea } from './selectors'
  import CommentCard from './Record.svelte'
  import Timeline from './Timeline.svelte'
  import TopicMap from './TopicMap.svelte'

  import {
    datasetVersion,
    analysisLevel,
    analysisSelectionKeys,
    analysisVersion,
    invalidSelection,
    timelineDefaults,
    readCollectionSpec,
    readSelection,
    sameCollection,
    selectionParams,
    selectionUrl,
    views,
    writeCollectionSpec,
    type CollectionSpec,
  } from './navigation'
  const freshnessKey = 'public-comment-explorer.freshness.v1'
  const dayMs = 86_400_000
  const keyName = 'public-comment-explorer.api-key.v1'
  const pageSize = 10
  // Measured in Chromium against the public archive.
  const filesPerSecond = 40
  const browserLimit = 100_000
  const loadStep = 500
  // Fewer examples open under a topic row, so later topics stay within reach.
  const inlineExamples = 3
  const stages: Record<Stage, string> = {
    loaded: 'Data loaded',
    browsing: 'Browsing and keyword search ready',
    groups: 'Repeated-text groups ready',
    smart: 'Smart search ready',
    topics: 'Topics and map ready',
  }
  let dataset = $state.raw<Dataset>()
  const mobileViewNames = ['Overview', 'Timeline', 'Wording', 'Topics', 'Comments']
  const viewIcons = ['overview', 'timeline', 'wording', 'topics', 'comments'] as const
  let view = $state<(typeof views)[number]>('Overview')
  // Kept here because the panel leaves the page on other tabs.
  let aboutOpen = $state(false)
  let stage = $state<Stage>()
  let filters = $state<Filter[]>([])
  let selection = $state<string>()
  let inspectedGroupId = $state<string>()
  let inspectedTopicId = $state<string>()
  // The topic whose details are open under its row. Map and legend choices use the inspector.
  let topicRow = $state<string>()
  let surpriseId = $state<string>()
  let stickyHeight = $state(0)
  let distinct = $state(true)
  let query = $state('')
  let queryDraft = $state('')
  let queryTimer: ReturnType<typeof setTimeout> | undefined
  let mode = $state<'smart' | 'exact' | 'fts'>('exact')
  let sort = $state('relevance')
  let collapse = $state(true)
  let page = $state(0)
  let input = $state('')
  // Set on submit only. Typing clears it, so a request never follows a keystroke.
  let topicQuery = $state.raw<{ term: string }>()
  let source = $state.raw<Source>()
  let scope = $state<Collection['scope']>('docket')
  let limit = $state<number | undefined>(500)
  let since = $state('')
  let persist = $state(false)
  let hasCheckpoint = $state(false)
  let liveRows = new Map<string, RawRow>()
  let activity = $state('')
  let resolving = $state(false)
  let resolveGeneration = 0
  let analysis = $state.raw<AnalysisClient>()
  let analysisBusy = $state('')
  /** Comments that have no wording groups yet are being compared. */
  let grouping = $state(false)
  let refreshing = $state(false)
  let analysisIssue = $state('')
  let ready = $state(false)
  let snapshotSmartReady = $state(false)
  let featuredId = $state<string | undefined>()
  let featuredPage: string | undefined
  let latestScope = $state(false)
  let showSyntheticExample = $state(false)
  let sample = $derived(
    showSyntheticExample && !import.meta.env.EXPLORER_HAS_SNAPSHOT ? adapter.example() : undefined,
  )
  let snapshotLoading = $state(false)
  let snapshotError = $state('')
  let snapshotController: AbortController | undefined
  let heavyOffer = $state(false)
  let runningSemantic = false
  let searchHits = $state.raw<SearchHit[]>([])
  let searchBusy = $state(false)
  let searchIssue = $state('')
  let summary = $state.raw<Counts>()
  let key = $state('')
  let storeIssue = $state('')
  let needsConfirm = $state(false)
  let confirmVia = $state<'api' | 'mirror'>('api')
  // Where to load from when the archive has the regulation.
  let loadFrom = $state<'api' | 'mirror'>('mirror')
  // What the archive knows about the resolved reference. It applies only while `id` matches.
  let archive = $state.raw<{
    id: string
    status: 'found' | 'missing' | 'failed'
    count?: number
    files?: number
    updated?: string
  }>()
  let archiveController: AbortController | undefined
  let mirrorProgress = $state.raw<MirrorProgress>()
  let checkRunning = $state(false)
  let runningVia: 'api' | 'mirror' = 'api'
  let entryError = $state('')
  let controller: AbortController | undefined
  let busy = $state(false)
  let collected = $state(0)
  let expected = $state(0)
  let request = $state.raw<Collection>()
  let issue = $state('')
  let fileInput: HTMLInputElement
  let importWorker = $state.raw<Worker>()
  let exportIssue = $state('')
  let keyOpen = $state(false)
  let keyDraft = $state('')
  let keyShown = $state(false)
  let keyAccepted = $state(false)
  let keyStatus = $state<HTMLParagraphElement>()
  let keyToggle: HTMLButtonElement
  let keyClose = $state<HTMLButtonElement>()
  // The check whose result is shown as a passing message. Later it is under About this dataset.
  let newCheck = $state.raw<OfficialCheck>()
  let remember = $state(false)
  let connection = $state(false)
  let checking = $state(false)
  let keyIssue = $state('')
  let keyGeneration = 0
  const importFiles = new SvelteMap<string, File>()
  let observedUrl = ''
  let missingImport = $state<{ id: string; selection: string }>()
  let timeline = $state({ ...timelineDefaults })
  let refreshFor = $state('')
  let refreshStatus = $state('')
  let savingRefresh = $state(false)
  let refreshIssue = $state('')
  let updatesAvailable = $state(false)
  let freshnessController: AbortController | undefined
  let navigationReady = $state(false)
  let localDatasetId = $state('')
  let lastNavigation = ''
  let openAtTop = false
  // Where the visitor was on the home page, to return to with Back.
  let homeScroll = $state<number>()
  let activeCollection = $state.raw<Collection>()
  let pendingLink = $state.raw<{ params: URLSearchParams; spec: CollectionSpec }>()
  let checkingCollectionCache = $state(false)
  let shareStatus = $state('')
  let shareLink = $state('')
  let menuOpen = $state(false)
  let shareDialog = $state<HTMLDialogElement>()
  let filterDialog = $state<HTMLDialogElement>()
  let exportDialog = $state<HTMLDialogElement>()
  let exportScope = $state<'all' | 'selection' | 'search'>('all')
  let exportFormat = $state<'csv' | 'json'>('csv')
  let filterOpen = $state(false)
  let savedDialog: HTMLDialogElement
  let menuToggle: HTMLButtonElement
  let instructionsDialog: HTMLDialogElement
  let instructionsOpener: HTMLElement | undefined
  let restoreIssue = $state('')
  let pendingAnalysis = $state.raw<{
    params: URLSearchParams
    level: NonNullable<ReturnType<typeof analysisLevel>>
  }>()
  let expandedResult = $state('')
  let expandedResultPage = $state(0)
  let importLink = $state<URLSearchParams>()
  try {
    const storedKey = localStorage.getItem(keyName) ?? ''
    if (storedKey === 'DEMO_KEY') localStorage.removeItem(keyName)
    else {
      key = storedKey
      keyDraft = storedKey
      connection = !!storedKey
      remember = !!storedKey
    }
  } catch {
    keyIssue = 'Local storage is unavailable. You can connect for this session.'
  }

  let records = $derived(dataset?.records ?? [])
  // Cards leave out a document that every card would repeat.
  let sharedParent = $derived.by(() => {
    const parents = new Set(records.map((record) => record.parent))
    return parents.size === 1 ? [...parents][0] : undefined
  })
  setContext(
    'hideParent',
    (parent: string) =>
      parent === sharedParent || !!dataset?.source?.endsWith(`/document/${encodeURIComponent(parent)}`),
  )
  let hasPersonalKey = $derived(!!key && key !== 'DEMO_KEY')
  let archiveStatus = $derived(source && archive?.id === source.id ? archive : undefined)
  // A shared link names its own source, so the archive is offered before the lookup returns.
  let mirrorOffered = $derived(
    !!source &&
      (archiveStatus
        ? archiveStatus.status === 'found' && archiveStatus.count !== 0
        : pendingLink?.spec.via === 'mirror'),
  )
  let previewLimit = $derived(pendingLink ? (limit ?? 0) : demoLimit)
  let canPreview = $derived(
    !hasPersonalKey &&
      !mirrorOffered &&
      !latestScope &&
      Number.isInteger(previewLimit) &&
      previewLimit >= 1 &&
      previewLimit <= demoLimit,
  )
  // The closed options must still say what the Load button will do.
  let optionsSummary = $derived.by(() => {
    const what = scope === 'document' ? 'This document' : 'Whole docket'
    const kept = persist ? ', progress kept' : ''
    if (latestScope) return `${what}, all comments${kept}`
    if (!mirrorOffered && !hasPersonalKey && !pendingLink)
      return canPreview ? `${what}, preview of up to ${previewLimit} comments${kept}` : what + kept
    const count =
      Number.isInteger(limit) && limit! >= 1 && limit! <= browserLimit
        ? `up to ${limit!.toLocaleString()} ${limit === 1 ? 'comment' : 'comments'}`
        : 'check the comment limit'
    return `${what}, ${count}${since ? `, posted on or after ${formatDay(since, 'short')}` : ''}${kept}`
  })
  let optionsOpen = $state(false)
  let sourceId = $derived(source?.id)
  // Open the options for a new source only when a link or an earlier choice changed them.
  $effect(() => {
    if (sourceId)
      optionsOpen = untrack(() => !latestScope && (scope !== 'docket' || limit !== 500 || !!since || persist))
  })
  let loadedCommentCount = $derived(
    `${collected.toLocaleString()} ${collected === 1 ? 'comment' : 'comments'} loaded`,
  )
  let snapshotTotal = $derived(snapshotSourceTotal(dataset))
  let snapshotCoverage = $derived(
    dataset?.origin === 'snapshot' ? publishedCoverage(records.length, snapshotTotal) : undefined,
  )
  // Exact numbers over every comment lead unless a filter narrows the view to the loaded records.
  let full = $derived(dataset?.origin === 'snapshot' ? dataset.fullAnalysis : undefined)
  let whole = $derived(full && !filters.length ? full : undefined)
  let coverageKind = $derived(sampleKind(dataset))
  let sampled = $derived(coverageKind === 'complete' ? '' : 'sampled ')
  let index = $derived(indexMessages(dataset?.messages ?? []))
  let byId = $derived(new Map(records.map((record) => [record.id, record])))
  let matched = $derived(records.filter((record) => matches(record, filters, index)))
  let fullLabels = $derived(full ? fullTopicLabels(full) : undefined)
  let quoteContext = $derived(dataset ? excerptContext(dataset) : [])
  let inline = $derived(summary?.text_eligible ?? matched.filter((record) => record.text).length)
  let repeats = $derived(
    summary?.repeated ?? matched.filter((record) => record.text && index.get(record.id)?.groupId).length,
  )
  let attachmentTotal = $derived(
    summary?.with_attachments ?? matched.filter((record) => (record.attachmentCount ?? 0) > 0).length,
  )
  let grouped = $derived(stage === 'groups' || stage === 'smart' || stage === 'topics')
  let smartReady = $derived(
    dataset?.origin === 'snapshot' ? snapshotSmartReady : stage === 'smart' || stage === 'topics',
  )
  let effectiveMode: typeof mode = $derived(
    (smartReady && mode === 'smart') || (ready && mode === 'fts') ? mode : 'exact',
  )
  let searchUnavailable = $derived(!!query.trim() && mode !== effectiveMode)
  let smartMode = $derived(effectiveMode === 'smart')
  let exactQuery = $derived(effectiveMode === 'exact' ? query.trim() : '')
  let unsupportedQuery = $derived(
    dataset?.origin === 'synthetic' &&
      smartMode &&
      !!query.trim() &&
      !Object.hasOwn(dataset?.smartQueries ?? {}, query.trim().toLocaleLowerCase()),
  )
  let usesWorkerSearch = $derived(
    !!dataset &&
      dataset.origin !== 'synthetic' &&
      ready &&
      !searchUnavailable &&
      !!query.trim() &&
      (dataset.origin !== 'snapshot' || effectiveMode !== 'exact'),
  )
  let hitEvidence = $derived(new Map(searchHits.map((hit) => [hit.record_id, hit.evidence.text])))
  let returned = $derived(
    !dataset || searchUnavailable
      ? []
      : usesWorkerSearch
        ? searchHits.flatMap((hit) => byId.get(hit.record_id) ?? [])
        : search(dataset, matched, smartMode ? 'smart' : 'exact', query),
  )
  let sorted = $derived(
    sort === 'relevance'
      ? returned
      : [...returned].sort((a, b) => {
          if (!a.posted || !b.posted) return Number(!!b.posted) - Number(!!a.posted)
          return sort === 'newest' ? b.posted.localeCompare(a.posted) : a.posted.localeCompare(b.posted)
        }),
  )
  let entries = $derived(collapse && index.size ? groupResults(sorted, index) : undefined)
  let entryCount = $derived(entries?.length ?? sorted.length)
  let lastPage = $derived(Math.max(0, Math.ceil(entryCount / pageSize) - 1))
  let currentPage = $derived(Math.min(lastPage, page))
  let visibleEntries = $derived.by(() => {
    const start = currentPage * pageSize
    const end = start + pageSize
    return entries ? entries.slice(start, end) : sorted.slice(start, end).map((record) => [record])
  })
  let groupFilter = $derived(filters.find((filter) => filter.category === 'group')?.value)
  let topicFilter = $derived(filters.find((filter) => filter.category === 'topic')?.value)
  let unavailableSelection = $derived(
    dataset &&
      ((grouped &&
        [groupFilter, inspectedGroupId].some(
          (id) =>
            id &&
            !dataset?.messages.some((message) => message.groupId === id) &&
            !full?.groups.some((group) => group.id === id),
        )) ||
        (stage === 'topics' &&
          [topicFilter, inspectedTopicId].some(
            (id) =>
              id &&
              id !== unassigned &&
              !dataset?.topics.some((topic) => topic.id === id) &&
              !full?.topics.some((topic) => topic.id === id),
          )) ||
        (!busy && selection && !byId.has(selection))),
  )
  let dateFilter = $derived(filters.find((filter) => filter.category === 'date'))
  let groupBasis = $derived(comparisonScope('group'))
  let groupDenominator = $derived(groupBasis.filter((record) => record.text).length)
  let groupCounts = $derived(countGroups(groupBasis))
  let selectionGroupCounts = $derived(countGroups(matched))
  let allGroups = $derived((dataset?.messages ?? []).filter((message) => message.groupId))
  let rankedGroups = $derived(
    allGroups
      .map((message) => ({ message, count: groupCounts.get(message.groupId!) ?? 0 }))
      .filter((group) => group.count)
      .sort((a, b) => b.count - a.count),
  )
  let largestGroup = $derived.by(() => {
    let largest: { message: Message; count: number; tied: boolean } | undefined
    for (const message of allGroups) {
      const count = selectionGroupCounts.get(message.groupId!) ?? 0
      if (!count) continue
      if (!largest || count > largest.count) largest = { message, count, tied: false }
      else if (count === largest.count) largest.tied = true
    }
    return largest
  })
  let largestGroupExample = $derived.by(() => {
    if (!largestGroup || largestGroup.tied) return
    const message = largestGroup.message
    let example: CommentRecord | undefined
    for (const record of matched) {
      if (index.get(record.id)?.groupId !== message.groupId || !record.text) continue
      if (record.id === message.representative) return record
      if (!example || record.id < example.id) example = record
    }
    return example
  })
  let activeGroup = $derived(
    rankedGroups.find((group) => group.message.groupId === (inspectedGroupId ?? groupFilter)),
  )
  let groupSubmissions = $derived(
    activeGroup
      ? groupBasis.filter((record) => index.get(record.id)?.groupId === activeGroup?.message.groupId)
      : [],
  )
  let groupRepresentative = $derived(activeGroup ? byId.get(activeGroup.message.representative) : undefined)
  let topicBasis = $derived(comparisonScope('topic'))
  let topicBasisIds = $derived(new Set(topicBasis.map((record) => record.id)))
  let activeTopic = $derived(inspectedTopicId ?? topicFilter)
  let topicTotal = $derived(countUnits(topicBasis, index, distinct))
  let rankedTopics = $derived.by(() => {
    const counts = new SvelteMap<string, { submissions: number; units: Set<string> }>()
    for (const record of topicBasis) {
      if (!record.text) continue
      const message = index.get(record.id)
      const id = message?.topic ?? unassigned
      const current = counts.get(id) ?? { submissions: 0, units: new Set<string>() }
      current.submissions++
      current.units.add(message?.representative ?? record.id)
      counts.set(id, current)
    }
    const labels = topicLabels(dataset?.topics ?? [])
    return [...(dataset?.topics ?? []), { id: unassigned, keywords: ['No clear topic'], color: neutral }]
      .map((topic) => {
        const current = counts.get(topic.id)
        return {
          ...topic,
          label: labels.get(topic.id) ?? 'No clear topic',
          submissions: current?.submissions ?? 0,
          messages: current?.units.size ?? 0,
          count: (distinct ? current?.units.size : current?.submissions) ?? 0,
        }
      })
      .sort((a, b) => Number(a.id === unassigned) - Number(b.id === unassigned) || b.count - a.count)
  })
  let topicSummary = $derived(rankedTopics.find((topic) => topic.id === activeTopic))
  let previewTopic = $derived(topicSummary?.count ? topicSummary : undefined)
  let topicPoints = $derived(
    (dataset?.messages ?? []).filter((message) => message.members.some((id) => topicBasisIds.has(id))),
  )
  // The message that stands for each topic: its recorded example when selected, else the first.
  let typicalMessages = $derived.by(() => {
    const byRepresentative = new SvelteMap(topicPoints.map((message) => [message.representative, message]))
    const typical = new SvelteMap<string, Message>()
    for (const topic of dataset?.topics ?? []) {
      const example = topic.examples?.find((id) => topicBasisIds.has(id) && byRepresentative.has(id))
      if (example) typical.set(topic.id, byRepresentative.get(example)!)
    }
    for (const message of topicPoints) {
      const id = message.topic ?? unassigned
      if (!typical.has(id)) typical.set(id, message)
    }
    return typical
  })
  let previewExample = $derived(previewTopic && typicalMessages.get(previewTopic.id))
  let points = $derived(topicPoints.filter((message) => message.point))
  let plottedTopics = $derived.by(() => {
    const counts = new SvelteMap<string, number>()
    for (const message of points) {
      const id = message.topic ?? unassigned
      counts.set(id, (counts.get(id) ?? 0) + 1)
    }
    return rankedTopics.flatMap((topic) =>
      counts.has(topic.id) ? [{ ...topic, count: counts.get(topic.id)! }] : [],
    )
  })
  let inspected = $derived(
    selection
      ? (byId.get(selection) ??
          topicBasis.find((record) => index.get(record.id)?.representative === selection))
      : undefined,
  )
  let includesAttachmentText = $derived(datasetIncludesAttachmentText(dataset))
  let textLabel = $derived(includesAttachmentText ? 'usable text' : 'inline text')
  let findings = $derived.by(() =>
    view === 'Overview' && whole
      ? fullFindings(whole, dataset?.postedCounts, quoteContext)
      : view === 'Overview'
        ? summarizeFindings({
            context: quoteContext,
            records: matched,
            index,
            topics: stage === 'topics' ? dataset?.topics : undefined,
            grouped,
            words: filters.length ? undefined : dataset?.words,
            includesAttachmentText,
            sample: coverageKind,
            postedCounts: !filters.length && timeline.field === 'posted' ? dataset?.postedCounts : undefined,
            postedEvidence: !dateFilter?.value.startsWith('received/'),
            reportedTotal:
              !filters.length &&
              dataset?.origin === 'live' &&
              typeof dataset.provenance?.expected === 'number'
                ? dataset.provenance.expected
                : undefined,
          })
        : [],
  )
  // Findings over a growing or ungrouped collection change as it goes, so wait for both to finish.
  // A refresh, and a full load behind a published analysis, keep the findings already shown.
  let settling = $derived(grouping || (busy && !refreshing && !!request && dataset?.origin === 'live'))
  let quotes = $derived(
    view === 'Overview' && dataset ? selectQuotes(matched, dataset.messages, dataset.topics) : [],
  )
  let surpriseRecord = $derived(surpriseId ? matched.find((record) => record.id === surpriseId) : undefined)
  let timelineBasis = $derived(dateFilter ? comparisonScope('date') : matched)
  let postedDay = $derived.by(() => {
    const date = filters.find((filter) => filter.category === 'date')
    const [field, from, to] = date?.value.split('/') ?? []
    return field === 'posted' && from === to ? from : ''
  })
  let groupPage = $state(0)
  let topicPage = $state(0)
  let topicExamples = $derived(
    topicPoints
      .filter((message) => (message.topic ?? unassigned) === activeTopic)
      .sort(
        (a, b) =>
          Number(b === typicalMessages.get(activeTopic!)) - Number(a === typicalMessages.get(activeTopic!)),
      )
      .flatMap(
        (message) =>
          byId.get(message.representative) ??
          byId.get(message.members.find((id) => topicBasisIds.has(id)) ?? '') ??
          [],
      ),
  )

  $effect(() => {
    const client = analysis
    const resultStage = stage
    const ids = filters.length ? matched.map((record) => record.id) : null
    summary = undefined
    if (!client || !ready || !resultStage || dataset?.origin === 'snapshot') return
    let current = true
    void client
      .summarize(ids)
      .then((value) => {
        if (current) summary = value
      })
      .catch(() => {})
    return () => {
      current = false
    }
  })

  $effect(() => {
    const client = analysis
    const text = query.trim()
    const searchMode = effectiveMode
    const count = matched.length
    const ids = filters.length ? matched.map((record) => record.id) : null
    searchHits = []
    searchIssue = ''
    searchBusy = false
    if (!client || !usesWorkerSearch || !text) return
    let current = true
    searchBusy = true
    void client
      .query(text, searchMode, ids, count)
      .then(({ hits }) => {
        if (current) searchHits = hits
      })
      .catch((error: Error) => {
        if (current) searchIssue = error.message
      })
      .finally(() => {
        if (current) searchBusy = false
      })
    return () => {
      current = false
    }
  })

  let shareableDataset = $derived(
    dataset?.origin === 'synthetic' || dataset?.origin === 'snapshot' || !!activeCollection,
  )
  let navigation = $derived.by(() => {
    if (!dataset) return new URLSearchParams()
    const params = selectionParams(
      dataset.origin,
      {
        view,
        filters,
        query,
        mode,
        sort,
        collapse,
        distinct,
        selection,
        inspectedGroupId,
        inspectedTopicId,
        page,
        groupPage,
        topicPage,
        timeline,
      },
      !!dataset.fullAnalysis,
    )
    if (dataset.origin === 'snapshot' && featuredId) params.set('featured', featuredId)
    return activeCollection ? writeCollectionSpec(params, activeCollection) : params
  })
  let navigationKey = $derived(
    dataset && !shareableDataset ? `${localDatasetId}:${navigation}` : navigation.toString(),
  )

  $effect(() => {
    if (!navigationReady || (busy && pendingLink) || pendingAnalysis || navigationKey === lastNavigation)
      return
    const local = dataset && !shareableDataset
    const url = untrack(() => (local ? selectionUrl(new URLSearchParams()) : shareUrl()))
    const state = local
      ? { explorer: { id: localDatasetId, selection: untrack(() => versionedSelection()).toString() } }
      : null
    history.pushState(state, '', url)
    observedUrl = location.href
    lastNavigation = navigationKey
    shareStatus = ''
    // Scrolling after the new history entry exists keeps the home page's own position.
    if (openAtTop) window.scrollTo(0, 0)
    openAtTop = false
  })

  /** Call before an analysis replaces the home page. A loading message can shift the page after a click. */
  function leaveHome(position = window.scrollY) {
    if (dataset) return
    history.replaceState({ ...history.state, homeScroll: position }, '')
    openAtTop = true
  }

  function restoreSelection(params: URLSearchParams) {
    if (!dataset) return
    clearTimeout(queryTimer)
    expandedResult = ''
    pendingAnalysis = undefined
    const version = params.get('version')
    const changed = !!version && version !== datasetVersion(dataset)
    const safe = new SvelteURLSearchParams(params)
    const level = analysisLevel(params)
    const expected = params.get('analysis')
    const readyForSelection = level === 'groups' ? grouped : stage === 'topics'
    const analysisChanged = !!(
      expected &&
      level &&
      readyForSelection &&
      expected !== analysisVersion(dataset, level)
    )
    if (changed || analysisChanged || (level && !readyForSelection)) {
      for (const key of [...analysisSelectionKeys, 'page', 'groupPage', 'topicPage']) safe.delete(key)
    }
    if (!changed && level && !readyForSelection) pendingAnalysis = { params, level }
    const restored = readSelection(safe, dataset)
    restoreIssue = changed
      ? 'This collection differs from the shared version. Group, topic, map and message selections were cleared.'
      : analysisChanged
        ? 'This analysis differs from the shared version. Group, topic, map and message selections were cleared.'
        : invalidSelection(params)
          ? 'Some options in this link are invalid. The available selection has been restored.'
          : ''
    view = restored.view
    filters = restored.filters
    query = restored.query
    mode = restored.mode
    sort = restored.sort
    collapse = restored.collapse
    distinct = restored.distinct
    selection = restored.selection
    inspectedGroupId = restored.inspectedGroupId
    inspectedTopicId = restored.inspectedTopicId
    page = restored.page
    groupPage = restored.groupPage
    topicPage = restored.topicPage
    timeline = restored.timeline
    queryDraft = query
  }

  $effect(() => {
    const current = dataset
    const pending = pendingAnalysis
    if (!current || !pending || !(pending.level === 'groups' ? grouped : stage === 'topics')) return
    untrack(() => {
      pendingAnalysis = undefined
      const expected = pending.params.get('analysis')
      if (expected && analysisVersion(current, pending.level) !== expected) {
        restoreIssue =
          'This analysis differs from the shared version. Group, topic, map and message selections were cleared.'
        return
      }
      const restored = readSelection(pending.params, current)
      const isAnalysisFilter = (filter: Filter) =>
        analysisSelectionKeys.some((key) => key === filter.category)
      filters = [
        ...filters.filter((filter) => !isAnalysisFilter(filter)),
        ...restored.filters.filter(isAnalysisFilter),
      ]
      selection = restored.selection
      inspectedGroupId = restored.inspectedGroupId
      inspectedTopicId = restored.inspectedTopicId
      groupPage = restored.groupPage
      topicPage = restored.topicPage
      page = restored.page
    })
  })

  function restoreLocation() {
    exportDialog?.close()
    filterDialog?.close()
    shareDialog?.close()
    const url = new URL(location.href)
    const previous = observedUrl ? new URL(observedUrl) : undefined
    observedUrl = url.href
    const params = url.searchParams
    const local = history.state?.explorer
    homeScroll = history.state?.homeScroll
    importLink = undefined
    if (params.has('format') && params.get('format') !== '1') {
      home()
      entryError = 'This shared view uses an unsupported link format.'
      return
    }
    if (!local && url.hash && previous?.search === url.search && previous.hash !== url.hash) {
      if (dataset?.origin === 'import')
        history.replaceState(
          { explorer: { id: localDatasetId, selection: versionedSelection().toString() } },
          '',
        )
      return
    }
    shareStatus = ''
    shareLink = ''
    if (local) {
      if (dataset?.origin !== 'import' || local.id !== localDatasetId) {
        home()
        missingImport = local
        const imported = importFiles.get(local.id)
        if (imported) readImport(imported)
      }
      restoreSelection(new URLSearchParams(local.selection))
    } else if (params.get('data') === 'import') {
      if (dataset?.origin === 'import' && params.get('version') === datasetVersion(dataset))
        restoreSelection(params)
      else {
        home()
        if (/^1-\d+-[a-z0-9]+$/.test(params.get('version') ?? '')) importLink = params
        else entryError = 'This imported collection link is invalid.'
      }
    } else if (params.get('data') === 'example') {
      if (dataset?.origin !== 'synthetic') openExample(true)
      restoreSelection(params)
    } else if (params.get('data') === 'snapshot') {
      if (dataset?.origin === 'snapshot' && featuredId === (params.get('featured') ?? undefined))
        restoreSelection(params)
      else {
        home()
        void openSnapshot(params)
      }
    } else {
      const spec = readCollectionSpec(params)
      if (spec && activeCollection && sameCollection(activeCollection, spec)) {
        restoreSelection(params)
      } else {
        if (dataset || snapshotLoading || pendingLink || request || missingImport || importWorker) home()
        if (spec) void openCollectionLink({ params, spec })
        else if (params.get('data') === 'live') entryError = 'This collection link is invalid.'
        else if (!params.has('data') && history.state?.search) restoreSearch(history.state.search)
      }
    }
    lastNavigation = navigationKey
  }

  /** Remember the home search in its history entry, never in the address. */
  function keepSearch() {
    const search = { term: input, submitted: !!topicQuery }
    history.replaceState({ ...history.state, search }, '')
  }

  /** Show a remembered search again. It never sends a request, so only cached results return. */
  function restoreSearch(saved: { term: string; submitted: boolean }) {
    resolveGeneration++
    resolving = false
    source = undefined
    needsConfirm = false
    entryError = ''
    input = saved.term
    topicQuery = saved.submitted && hasCachedSearch(saved.term) ? { term: saved.term } : undefined
  }

  async function openCollectionLink(link: NonNullable<typeof pendingLink>) {
    pendingLink = link
    loadFrom = 'mirror'
    source = link.spec.source
    input = source.id
    scope = link.spec.scope
    limit = link.spec.limit
    since = link.spec.since
    needsConfirm = false
    entryError = ''
    checkingCollectionCache = true
    archive = undefined
    archiveController?.abort()
    try {
      const saved = await loadCheckpoint((request) => sameCollection(request, link.spec))
      if (pendingLink !== link || !saved) return
      hasCheckpoint = true
      if (!sameCollection(saved.request, link.spec)) return
      if (!saved.rows.length && !saved.complete) return
      restoreCheckpoint(saved, link.params)
      pendingLink = undefined
      lastNavigation = navigationKey
    } catch {
      // A fresh download is still available when browser storage is inaccessible.
    } finally {
      if (pendingLink === link || !pendingLink) checkingCollectionCache = false
      if (pendingLink === link && link.spec.via === 'mirror') void describeArchive(link.spec.source)
    }
  }

  /** Get the title and comment count of a shared archive link. */
  async function describeArchive(reference: Source) {
    const generation = resolveGeneration
    try {
      const found = await adapter.lookupMirror(reference)
      if (generation !== resolveGeneration || source?.id !== reference.id) return
      if (found) {
        source = found
        archive = { id: found.id, status: 'found' }
        void countArchive(found)
      } else archive = { id: reference.id, status: 'missing' }
    } catch {
      if (generation === resolveGeneration && source?.id === reference.id)
        archive = { id: reference.id, status: 'failed' }
    }
  }

  async function countArchive(found: Source) {
    archiveController?.abort()
    const controller = new AbortController()
    archiveController = controller
    try {
      const listing = await listComments(found.docket, { signal: controller.signal })
      if (controller.signal.aborted || archive?.id !== found.id) return
      archive = {
        id: found.id,
        status: 'found',
        count: listing.groups.size,
        files: listing.reads,
        updated: listing.updated,
      }
    } catch {
      // Loading lists the archive again and reports any failure.
    }
  }

  /** Files to fetch for this many comments. Some comments have several copies. */
  function filesFor(comments: number) {
    const { count, files } = archiveStatus ?? {}
    return count && files ? Math.ceil((Math.min(comments, count) * files) / count) : comments
  }

  /** Files left to read in the archive, at the rate seen so far. */
  function remainingFiles({ archived, checked, files }: MirrorProgress) {
    return Math.ceil((archived - checked) * (checked ? Math.max(1, files / checked) : 1))
  }

  function loadTime(files: number) {
    const seconds = Math.max(1, Math.ceil(files / filesPerSecond))
    if (seconds < 90) return `about ${seconds} ${seconds === 1 ? 'second' : 'seconds'}`
    return `about ${Math.round(seconds / 60).toLocaleString()} minutes`
  }

  function restoreCheckpoint(saved: Checkpoint & { rows: RawRow[] }, params?: URLSearchParams) {
    localDatasetId = crypto.randomUUID()
    request = saved.request
    mirrorProgress = saved.mirror
    persist = true
    liveRows = new Map(saved.rows.map((row) => [row.commentId, row]))
    collected = saved.rows.length
    expected = saved.expected ?? 0
    if (collected || saved.complete) {
      activeCollection = saved.request
      dataset = collectionDataset(
        saved.request,
        saved.rows,
        !saved.complete || (!!saved.issue && !saved.mirror),
        saved.expected,
        saved.mirror,
      )
      stage = 'loaded'
      if (params) restoreSelection(params)
    }
    if (!saved.complete) {
      issue = saved.issue ?? 'A local collection checkpoint is ready to resume.'
      if (dataset) void analyze(false)
    } else {
      request = undefined
      issue = saved.issue ?? ''
      void analyze(!saved.request.preview)
    }
  }

  function versionedSelection() {
    const params = new SvelteURLSearchParams(navigation)
    if (dataset && !busy) params.set('version', datasetVersion(dataset))
    return params
  }

  function shareUrl() {
    return selectionUrl(versionedSelection())
  }

  function openShare() {
    if (!dataset) return
    if (queryDraft !== query) commitQuery()
    const params = versionedSelection()
    params.set('format', '1')
    if (dataset.origin === 'import') {
      // Keep locally sourced filter values, identifiers and search text out of portable URLs.
      for (const key of [
        'q',
        'topic',
        'group',
        'parent',
        'organization',
        'message',
        'inspectGroup',
        'inspectTopic',
        'area',
        'page',
        'groupPage',
        'topicPage',
      ])
        params.delete(key)
      params.set('data', 'import')
    }
    const level = analysisLevel(params)
    if (level && (level === 'groups' ? grouped : stage === 'topics'))
      params.set('analysis', analysisVersion(dataset, level))
    // The static page has link-preview details but can only open the unchanged Overview.
    const plain = [...params.keys()].every((name) => ['data', 'featured', 'format', 'version'].includes(name))
    shareLink =
      dataset.origin === 'snapshot' && featuredPage && plain
        ? new URL(featuredPage, new URL(location.pathname, location.origin)).href
        : new URL(location.pathname + '?' + params.toString(), location.origin).href
    shareStatus = ''
    shareDialog?.showModal()
  }

  async function copySelectionLink() {
    try {
      await navigator.clipboard.writeText(shareLink)
      shareStatus = 'Link copied.'
    } catch {
      const field = shareDialog?.querySelector('input')
      field?.focus()
      field?.select()
      shareStatus = 'Select and copy this link.'
    }
  }

  async function openSavedCollection() {
    try {
      const saved = await loadCheckpoint()
      if (!saved) return
      goHome()
      restoreCheckpoint(saved)
    } catch {
      storeIssue = 'The saved collection could not be opened.'
    }
  }

  function closeAnalysis() {
    analysis?.close()
    analysis = undefined
    ready = false
    snapshotSmartReady = false
    summary = undefined
    analysisBusy = ''
    analysisIssue = ''
    grouping = false
    heavyOffer = false
    runningSemantic = false
  }

  async function analyze(startSemantic = true) {
    const initial = dataset
    if (!initial || initial.origin === 'synthetic' || initial.origin === 'snapshot') return
    closeAnalysis()
    const client = new AnalysisClient(crypto.randomUUID())
    analysis = client
    grouping = !initial.messages.length
    const progress = (message: string) => {
      if (analysis === client) analysisBusy = message
    }
    try {
      progress('Loading the Python worker')
      await client.load(initial, progress)
      if (analysis !== client) return
      ready = true
      stage = 'browsing'
      if (!initial.records.some((record) => record.text)) return
      progress('Finding repeated messages')
      const groupedData = await client.group(initial)
      if (analysis !== client) return
      dataset = groupedData
      stage = 'groups'
      grouping = false
      const textSize = initial.records.reduce((sum, record) => sum + (record.text?.length ?? 0), 0)
      // Conservative policy based on the Phase 1 500-point projection and
      // 10,000-passage search benchmarks. Long texts also increase inference work.
      if (startSemantic && initial.records.length <= 500 && textSize <= 500_000) await runSemantic()
      else heavyOffer = true
    } catch (error) {
      if (analysis === client) analysisIssue = error instanceof Error ? error.message : 'Analysis failed.'
    } finally {
      if (analysis === client) {
        analysisBusy = ''
        grouping = false
      }
    }
  }

  async function runSemantic() {
    const client = analysis
    const initial = dataset
    if (!client || !initial || runningSemantic) return
    runningSemantic = true
    heavyOffer = false
    analysisIssue = ''
    const progress = (message: string) => {
      if (analysis === client) analysisBusy = message
    }
    try {
      progress('Preparing Smart search')
      const embeddings = await client.embed(initial.checkpointId, progress)
      if (analysis !== client) return
      if (!embeddings) {
        analysisIssue = 'No inline text could be embedded. Keyword search is available.'
        return
      }
      const embedded = {
        ...initial,
        provenance: { ...initial.provenance, embeddings: embeddings.manifest },
      }
      dataset = embedded
      stage = 'smart'
      const result = await client.topics(embedded, progress)
      if (analysis !== client) return
      dataset = result
      stage = 'topics'
      if (embeddings.skipped)
        analysisIssue = `${embeddings.skipped} text variants could not be aligned for Smart search.`
    } catch (error) {
      if (analysis === client) {
        analysisIssue = error instanceof Error ? error.message : 'Semantic analysis failed.'
        heavyOffer = stage !== 'smart'
      }
    } finally {
      if (analysis === client) {
        runningSemantic = false
        analysisBusy = ''
      }
    }
  }

  function stopAnalysis() {
    if (dataset?.origin === 'snapshot') {
      closeAnalysis()
      analysisIssue = 'Smart search stopped. Exact search is available.'
      return
    }
    const semantic = runningSemantic
    closeAnalysis()
    stage = dataset?.messages.length ? 'groups' : 'loaded'
    if (semantic) void analyze(false)
    else analysisIssue = 'Analysis stopped. You can restart it when ready.'
  }

  $effect(() => {
    const label = view === 'Repeated messages' ? 'Repeated wording' : view
    document.title = dataset
      ? `${dataset.title}: ${label} | Public Comment Explorer`
      : 'Public Comment Explorer'
  })

  onMount(() => {
    const params = new URLSearchParams(location.search)
    restoreLocation()
    navigationReady = true
    window.addEventListener('popstate', restoreLocation)
    let active = true
    if (!readCollectionSpec(params)) {
      void loadCheckpoint(() => !params.has('data') && !missingImport)
        .then((saved) => {
          if (!active || !saved) return
          hasCheckpoint = true
          if (
            params.has('data') ||
            dataset ||
            request ||
            busy ||
            importWorker ||
            snapshotLoading ||
            pendingLink ||
            missingImport
          )
            return
          restoreCheckpoint(saved)
        })
        .catch(() => {})
    }
    return () => {
      active = false
      pendingLink = undefined
      window.removeEventListener('popstate', restoreLocation)
    }
  })

  function trackMobileToolbarScroll(toolbar: HTMLElement) {
    const mobile = window.matchMedia('(max-width: 650px)')
    const expandedNearTop = 72
    const scrollThreshold = 12
    let turningPoint = Math.max(0, window.scrollY)
    let compact = false

    function update() {
      const y = Math.max(0, window.scrollY)
      // Measure from the last change in direction so small scroll reversals do not flicker.
      turningPoint = compact ? Math.max(turningPoint, y) : Math.min(turningPoint, y)
      const next =
        y > expandedNearTop &&
        (compact ? turningPoint - y < scrollThreshold : y - turningPoint >= scrollThreshold)
      if (next === compact) return
      compact = next
      turningPoint = y
      toolbar.classList.toggle('is-compact', compact)
    }

    function syncViewport() {
      window.removeEventListener('scroll', update)
      compact = false
      turningPoint = Math.max(0, window.scrollY)
      toolbar.classList.remove('is-compact')
      if (mobile.matches) window.addEventListener('scroll', update, { passive: true })
    }

    mobile.addEventListener('change', syncViewport)
    syncViewport()
    return () => {
      mobile.removeEventListener('change', syncViewport)
      window.removeEventListener('scroll', update)
    }
  }

  /** Close the menu. Focus moves to its button, which a dialog opened next gives it back to. */
  function closeMenu() {
    if (!menuOpen) return
    menuOpen = false
    if (menuToggle.getClientRects().length) menuToggle.focus()
  }

  function escapeMenu(event: KeyboardEvent) {
    if (event.key === 'Escape') closeMenu()
  }

  // A closed details element would keep the browser from showing what is wrong.
  function revealOptions(event: Event) {
    const input = event.currentTarget as HTMLInputElement
    const details = input.closest('details')
    if (!details || details.open) return
    // Safari does not focus a field that was hidden when it was checked, so check it again once shown.
    event.preventDefault()
    details.open = true
    requestAnimationFrame(() => input.reportValidity())
  }

  function openInstructions(opener?: HTMLElement) {
    instructionsOpener = opener
    instructionsDialog.showModal()
  }

  function closeInstructions() {
    const opener = instructionsOpener
    if (opener?.getClientRects().length) opener.focus()
    else if (opener && menuToggle?.getClientRects().length) menuToggle.focus()
    else (document.getElementById('open-help') ?? document.getElementById('main'))?.focus()
    instructionsOpener = undefined
  }

  function connectPersonalKey() {
    keyOpen = true
    void focusHeading('api-key')
  }

  async function closeConnection() {
    keyOpen = false
    keyShown = false
    keyAccepted = false
    await tick()
    // On a narrow screen the button that opened this is inside the closed menu.
    const opener = keyToggle.getClientRects().length ? keyToggle : menuToggle
    opener.focus()
  }

  async function clearLocalData() {
    if (busy) return
    try {
      await clearCheckpoint()
      hasCheckpoint = false
      if (dataset?.checkpointId) dataset = { ...dataset, checkpointId: undefined }
      persist = false
      storeIssue = ''
      if (request) request = { ...request, persist: false }
    } catch {
      storeIssue = 'Could not clear local collection data.'
    }
  }

  function comparisonScope(category: Category) {
    const comparisonFilters = filters.filter((filter) => filter.category !== category)
    return records.filter((record) => matches(record, comparisonFilters, index))
  }

  function countGroups(submissions: typeof records) {
    const counts = new SvelteMap<string, number>()
    for (const record of submissions) {
      const group = index.get(record.id)?.groupId
      if (group) counts.set(group, (counts.get(group) ?? 0) + 1)
    }
    return counts
  }

  async function focusHeading(id: string) {
    await tick()
    document.getElementById(id)?.focus()
  }

  function inspectGroup(message: Message) {
    inspectedGroupId = message.groupId
    groupPage = 0
    view = 'Repeated messages'
    void focusHeading('group-evidence')
  }

  function filterGroup(message: Message) {
    const excerpt = byId.get(message.representative)?.text ?? message.representative
    choose('group', message.groupId!, `Group · ${quote(excerpt, quoteContext, 40)}`)
  }

  async function expandTopic(id: string, row: HTMLElement) {
    const top = row.getBoundingClientRect().top
    const closing = topicRow === id && activeTopic === id && !selection
    inspectedTopicId = closing ? undefined : id
    topicRow = closing ? undefined : id
    selection = undefined
    topicPage = 0
    await tick()
    // Closing another row's details must not carry this row away.
    window.scrollBy(0, row.getBoundingClientRect().top - top)
  }

  function inspectTopic(id: string) {
    topicRow = undefined
    inspectedTopicId = id
    selection = undefined
    topicPage = 0
    void focusHeading('topic-evidence')
  }

  function setQuery(value: string, debounce = false) {
    clearTimeout(queryTimer)
    queryDraft = value
    if (debounce && value.trim()) queryTimer = setTimeout(commitQuery, 150)
    else commitQuery()
  }

  function commitQuery() {
    clearTimeout(queryTimer)
    query = queryDraft
    page = 0
  }

  function cancelImport() {
    importWorker?.terminate()
    importWorker = undefined
  }

  onDestroy(() => {
    snapshotController?.abort()
    freshnessController?.abort()
    archiveController?.abort()
    clearListings()
    clearTimeout(queryTimer)
    cancelImport()
    closeAnalysis()
    closeAcquisition()
  })

  function surprise() {
    surpriseId = pickRandom(matched, surpriseId)?.id
  }

  function showComments() {
    collapse = false
    page = 0
    view = 'Comments'
    void focusHeading('comments-heading')
  }

  function openFullGroup(id: string) {
    inspectedGroupId = id
    groupPage = 0
    view = 'Repeated messages'
    void focusHeading('group-evidence')
  }

  let groupQuotes = $derived(
    distinctExcerpts(
      rankedGroups.map(
        ({ message }) =>
          byId.get(message.representative)?.text ??
          matched.find((record) => message.members.includes(record.id))?.text ??
          message.representative,
      ),
      quoteContext,
    ),
  )

  let readableByTopic = $derived(new Map(rankedTopics.map((item) => [item.id, item.submissions])))

  function openFinding({ evidence }: Finding) {
    switch (evidence.kind) {
      case 'groups':
        selectView('Repeated messages')
        return
      case 'topics':
        selectView('Topics')
        return
      case 'dates':
        timeline = { ...timeline, field: 'posted', width: 1, share: false }
        selectView('Timeline')
        return
      case 'group': {
        const message = allGroups.find((entry) => entry.groupId === evidence.value)
        if (!message) return
        filterGroup(message)
        break
      }
      case 'topic':
        topic(evidence.value)
        break
      case 'day':
        choose(
          'date',
          `posted/${evidence.value}/${evidence.value}`,
          dateFilterLabel('posted', evidence.value),
        )
        break
      case 'attachments':
        choose('attachment', 'yes', 'Has attachments')
        break
    }
    browseSelection()
  }

  function openWord(word: string) {
    mode = 'exact'
    setQuery(word)
    showComments()
  }

  function browseSelection() {
    setQuery('')
    showComments()
  }

  function viewMapComments(bounds: MapArea) {
    // The map compares all topics across the remaining filters.
    if (topicFilter) clear('topic')
    apply(mapAreaFilter(bounds))
    browseSelection()
  }

  function apply(filter: Filter) {
    if (analysisSelectionKeys.some((key) => key === filter.category)) pendingAnalysis = undefined
    filters = [...filters.filter((current) => current.category !== filter.category), filter]
    page = 0
    groupPage = 0
    topicPage = 0
  }

  function clear(category?: Category) {
    if (!category || analysisSelectionKeys.some((key) => key === category)) pendingAnalysis = undefined
    filters = category ? filters.filter((filter) => filter.category !== category) : []
    page = 0
    groupPage = 0
    topicPage = 0
    if (!category || category === 'group') inspectedGroupId = undefined
    if (!category || category === 'topic') {
      selection = undefined
      inspectedTopicId = undefined
    }
  }

  function topic(id: string) {
    if (dataset) {
      if (inspectedTopicId !== id) selection = undefined
      inspectedTopicId = id
      apply({ category: 'topic', value: id, label: topicLabel(dataset, id) })
    }
  }

  function inspect(message: Message) {
    topicRow = undefined
    inspectedTopicId = message.topic ?? unassigned
    selection = message.representative
    topicPage = 0
    void focusHeading('message-evidence')
  }

  function reset() {
    aboutOpen = false
    localDatasetId = crypto.randomUUID()
    activeCollection = undefined
    missingImport = undefined
    freshnessController?.abort()
    freshnessController = undefined
    refreshFor = ''
    refreshStatus = ''
    savingRefresh = false
    refreshing = false
    refreshIssue = ''
    updatesAvailable = false
    pendingAnalysis = undefined
    expandedResult = ''
    topicRow = undefined
    surpriseId = undefined
    restoreIssue = ''
    timeline = { ...timelineDefaults }
    pendingLink = undefined
    checkingCollectionCache = false
    shareStatus = ''
    shareLink = ''
    snapshotError = ''
    snapshotController?.abort()
    snapshotController = undefined
    snapshotLoading = false
    closeAnalysis()
    cancelImport()
    exportIssue = ''
    clear()
    setQuery('')
    mode = 'exact'
    sort = 'relevance'
    collapse = true
    distinct = true
    view = 'Overview'
  }

  function openExample(fromLink = false) {
    if (!fromLink) leaveHome()
    abandonCollection()
    request = undefined
    issue = ''
    reset()
    dataset = adapter.example()
    stage = 'topics'
  }

  async function openSnapshot(link?: URLSearchParams, selectedId = link?.get('featured') ?? undefined) {
    if (snapshotController) return
    const position = window.scrollY
    const controller = new AbortController()
    snapshotController = controller
    snapshotLoading = true
    snapshotError = ''
    try {
      const item = selectedId
        ? (await loadFeatured(controller.signal)).find((entry) => entry.id === selectedId)
        : undefined
      if (selectedId && !item) throw new Error('Featured analysis unavailable')
      const loaded = await loadPublishedSnapshot(item, controller.signal)
      if (controller.signal.aborted) return
      if (!link) leaveHome(position)
      abandonCollection()
      request = undefined
      issue = ''
      reset()
      dataset = loaded
      distinct = !loaded.fullAnalysis
      featuredId = selectedId
      featuredPage = item?.page
      stage = 'topics'
      if (link) {
        restoreSelection(link)
        lastNavigation = navigationKey
      }
    } catch {
      if (!controller.signal.aborted) snapshotError = 'The public snapshot could not be loaded. Try again.'
    } finally {
      if (snapshotController === controller) {
        snapshotLoading = false
        snapshotController = undefined
      }
    }
  }

  async function enableSnapshotSmartSearch(requested: 'smart' | 'fts') {
    const initial = dataset
    if (initial?.origin !== 'snapshot' || analysisBusy) return
    closeAnalysis()
    const client = new AnalysisClient(crypto.randomUUID())
    analysis = client
    const progress = (message: string) => {
      if (analysis === client) analysisBusy = message
    }
    try {
      progress('Loading the Python worker')
      await client.load(initial, progress)
      if (analysis !== client) return
      ready = true
      if (requested === 'fts') return
      progress('Preparing Smart search')
      const result = await client.embed(undefined, progress)
      if (analysis !== client) return
      if (!result) throw new Error('Inline text could not be embedded.')
      snapshotSmartReady = true
      mode = 'smart'
      if (result.skipped)
        analysisIssue = `${result.skipped} text variants could not be aligned for Smart search.`
    } catch (error) {
      if (analysis === client) analysisIssue = error instanceof Error ? error.message : 'Smart search failed.'
    } finally {
      if (analysis === client) analysisBusy = ''
    }
  }

  function goHome() {
    menuOpen = false
    homeScroll = undefined
    importLink = undefined
    if (missingImport || (!dataset && new URLSearchParams(location.search).has('data'))) {
      history.pushState(null, '', selectionUrl(new URLSearchParams()))
      observedUrl = location.href
      lastNavigation = ''
    }
    home()
  }

  function home() {
    resolveGeneration++
    archiveController?.abort()
    resolving = false
    topicQuery = undefined
    source = undefined
    input = ''
    limit = 500
    since = ''
    latestScope = false
    entryError = ''
    abandonCollection()
    dataset = undefined
    request = undefined
    issue = ''
    stage = undefined
    reset()
  }

  async function collectMoreFromPreview() {
    const previous = activeCollection ?? request
    if (busy || !previous?.preview) return
    if (!hasPersonalKey) {
      connectPersonalKey()
      return
    }
    home()
    source = previous.source
    input = previous.source.url
    scope = previous.scope
    since = previous.since ?? ''
    await focusHeading('docket-reference')
  }

  async function prepareFullDocument(url: string) {
    loadFrom = 'mirror'
    if (dataset) {
      source = { ...adapter.resolve(url), title: dataset.title, officialSummary: dataset.officialSummary }
      scope = 'document'
      latestScope = true
      limit = browserLimit
      since = ''
      needsConfirm = true
      confirmVia = 'api'
      // The archive needs no key, so look there first.
      archive = undefined
      resolveGeneration++
      void describeArchive(source)
      return
    }
    input = url
    source = adapter.resolve(url)
    scope = 'document'
    entryError = ''
    resolveGeneration++
    resolving = false
    pendingLink = undefined
    checkingCollectionCache = false
    latestScope = true
    limit = 100000
    since = ''
    needsConfirm = false
    await tick()
    document.getElementById('find-regulation')?.scrollIntoView({ block: 'nearest' })
  }

  async function resolve() {
    const generation = ++resolveGeneration
    loadFrom = 'mirror'
    entryError = ''
    needsConfirm = false
    topicQuery = undefined
    if (!isReference(input)) {
      resolving = false
      source = undefined
      if (normalizeTerm(input).length < 2) entryError = 'Enter at least two characters to search.'
      else topicQuery = { term: input }
      return
    }
    resolving = true
    try {
      const reference = adapter.resolve(input)
      const published = await loadFeatured().catch(() => [])
      if (generation !== resolveGeneration) return
      const match = published.find((item) => item.document === reference.id)
      if (match) {
        await openSnapshot(undefined, match.id)
        return
      }
      // The archive needs no key. The official API is asked only when the archive cannot help.
      archive = undefined
      let resolved: Source | undefined
      let status: 'found' | 'missing' | 'failed' = 'missing'
      try {
        resolved = await adapter.lookupMirror(reference)
        if (resolved) status = 'found'
      } catch {
        status = 'failed'
      }
      if (generation !== resolveGeneration) return
      resolved ??= await adapter.lookup(reference, key || 'DEMO_KEY')
      if (generation !== resolveGeneration) return
      source = resolved
      scope = latestScope && resolved.kind === 'document' ? 'document' : 'docket'
      archive = { id: resolved.id, status }
      if (status === 'found') void countArchive(resolved)
    } catch (error) {
      if (generation !== resolveGeneration) return
      source = undefined
      entryError = error instanceof Error ? error.message : 'Could not find this regulation.'
    } finally {
      if (generation === resolveGeneration) resolving = false
    }
  }

  function stop() {
    if (controller && !savingRefresh) {
      controller.abort()
      activity = 'Saving collection progress'
    }
  }

  function abandonCollection() {
    stop()
    controller = undefined
    busy = false
  }

  $effect(() => {
    const collection = activeCollection
    const saved = dataset?.checkpointId
    if (!collection || collection.preview || !saved || busy || request) return
    untrack(() => {
      void checkFreshness(collection)
    })
  })

  async function checkFreshness(collection: Collection) {
    if (freshnessController || !collection.startedAt) return
    const downloaded = Date.parse(collection.startedAt)
    if (!(Date.now() - downloaded >= dayMs)) return
    let previous: { id: string; at: number; counts?: string; available?: boolean } | undefined
    try {
      const stored = JSON.parse(localStorage.getItem(freshnessKey) ?? 'null')
      if (stored?.id === collection.id) previous = stored
    } catch {
      // Freshness checks are optional when storage is unavailable.
      return
    }
    updatesAvailable = !!previous?.available
    if (previous && Date.now() - previous.at < dayMs) return
    const run = new AbortController()
    freshnessController = run
    const attempt = { ...previous, id: collection.id, at: Date.now() }
    try {
      localStorage.setItem(freshnessKey, JSON.stringify(attempt))
      // The archive needs no key. It is compared with the listing read at load time.
      if (collection.via === 'mirror') {
        const changed = await archiveChanged(
          collection.source.docket,
          mirrorProgress ?? {},
          collection.startedAt,
          run.signal,
        )
        if (run.signal.aborted || activeCollection?.id !== collection.id) return
        updatesAvailable ||= changed
        localStorage.setItem(freshnessKey, JSON.stringify({ ...attempt, available: updatesAvailable }))
        return
      }
      const fresh = await adapter.freshness(collection, key || 'DEMO_KEY', run.signal)
      if (run.signal.aborted || activeCollection?.id !== collection.id) return
      const counts = fresh.counts ? JSON.stringify(fresh.counts) : undefined
      const total = fresh.counts?.every(([, count]) => count !== null)
        ? fresh.counts.reduce((sum, [, count]) => sum + (count ?? 0), 0)
        : undefined
      const comparisonCount =
        expected ||
        (!dataset?.partial && !collection.since && collected < collection.limit ? collected : undefined)
      updatesAvailable =
        updatesAvailable ||
        Date.parse(fresh.latest) > downloaded ||
        (total !== undefined && comparisonCount !== undefined && total !== comparisonCount) ||
        (!!counts && !!previous?.counts && previous.counts !== counts)
      localStorage.setItem(
        freshnessKey,
        JSON.stringify({ ...attempt, counts: counts ?? previous?.counts, available: updatesAvailable }),
      )
    } catch {
      // A failed background check leaves the saved collection available.
    } finally {
      if (freshnessController === run) freshnessController = undefined
    }
  }

  async function refreshCollection() {
    const previous = activeCollection
    if (!previous || busy) return
    refreshIssue = ''
    const fromMirror = previous.via === 'mirror'
    if (!fromMirror && (!key || key === 'DEMO_KEY')) {
      refreshFor = previous.id
      keyOpen = true
      void focusHeading('api-key')
      return
    }
    refreshFor = ''
    freshnessController?.abort()
    const savedId = dataset?.checkpointId
    const replacement = {
      ...previous,
      id: crypto.randomUUID(),
      startedAt: new Date().toISOString(),
      persist: false,
    }
    const rows = new Map<string, RawRow>()
    const run = new AbortController()
    controller = run
    runningVia = fromMirror ? 'mirror' : 'api'
    busy = true
    refreshing = true
    activity = 'Refreshing comments'
    refreshStatus = 'Refreshing comments…'
    try {
      const report = (event: AdapterEvent) => {
        if (controller === run && event.type === 'progress')
          refreshStatus = `Refreshing comments… ${event.collected.toLocaleString()} downloaded.`
      }
      const result = fromMirror
        ? await adapter.collectMirror(replacement, rows, run.signal, report, {
            publishDataset: false,
            fresh: true,
          })
        : await adapter.collect(replacement, key, rows, run.signal, report, { publishDataset: false })
      if (controller !== run) return
      // A few unreadable archive files must not block every later refresh.
      if (run.signal.aborted || !result.complete || (result.missing && !fromMirror))
        throw new Error(result.issue || 'Refresh paused.')
      const { expected: refreshExpected, issue: collectionIssue } = result
      const refreshedMirror = 'mirror' in result ? (result.mirror as MirrorProgress) : undefined
      const next = { ...replacement, persist: !!savedId }
      const refreshedRows = [...rows.values()]
      if (savedId) {
        savingRefresh = true
        refreshStatus = 'Saving refreshed comments…'
        await saveCheckpoint(
          {
            request: next,
            complete: true,
            expected: refreshExpected,
            issue: collectionIssue,
            mirror: refreshedMirror,
          },
          refreshedRows,
          'replace',
          { replaceId: savedId },
        )
      }
      if (controller !== run) return
      showReplacement(next, rows, collectionIssue, refreshExpected, refreshedMirror)
      refreshStatus = 'Comments refreshed.'
      void analyze()
    } catch (error) {
      if (controller === run) {
        refreshStatus = ''
        refreshIssue = `Refresh failed. ${error instanceof Error ? error.message : 'Try again.'}`
      }
    } finally {
      if (controller === run) {
        controller = undefined
        refreshing = false
        savingRefresh = false
        busy = false
      }
    }
  }

  /** Show a new set of rows for the open collection and keep the visitor's selections. */
  function showReplacement(
    next: Collection,
    rows: Map<string, RawRow>,
    reason: string | undefined,
    total: number | undefined,
    mirror: MirrorProgress | undefined,
  ) {
    const params = new SvelteURLSearchParams(navigation)
    if (dataset) params.set('version', datasetVersion(dataset))
    request = undefined
    activeCollection = next
    liveRows = rows
    collected = rows.size
    expected = total ?? 0
    mirrorProgress = mirror
    dataset = collectionDataset(next, [...rows.values()], !!reason && !mirror, total, mirror)
    stage = 'loaded'
    issue = reason ?? ''
    updatesAvailable = false
    restoreSelection(params)
    const replaced = new SvelteURLSearchParams(navigation)
    replaced.set('version', datasetVersion(dataset))
    history.replaceState(history.state, '', selectionUrl(replaced))
    observedUrl = location.href
    lastNavigation = navigationKey
  }

  /** Keep the result of a check against the official API. The collection changes only if it saves. */
  async function applyCheck(checked: RawRow[], check: OfficialCheck) {
    const collection = activeCollection
    if (!collection || !mirrorProgress) return
    const rows = new Map(checked.map((row) => [row.commentId, row]))
    const mirror = { ...withoutLoaded(mirrorProgress, rows), verified: check }
    const reason =
      mirror.checked < mirror.archived
        ? `These comments are a random sample of ${collection.scope === 'document' ? "this document's comments" : 'the archive'}.`
        : undefined
    if (dataset?.checkpointId)
      await saveCheckpoint(
        { request: collection, complete: true, issue: reason, mirror },
        checked,
        'replace',
        { replaceId: collection.id },
      )
    if (activeCollection !== collection) return
    const selected = analysisSelectionKeys.some((name) => navigation.has(name))
    showReplacement(collection, rows, reason, undefined, mirror)
    newCheck = check
    // The check is expected to change the records. Warn only when it cleared a selection.
    if (!selected) restoreIssue = ''
    void analyze()
  }

  /** Continue a sample from where it stopped, without reading loaded comments again. */
  function loadMore(all: boolean) {
    const collection = activeCollection
    if (!collection || !mirrorProgress || busy || checkRunning) return
    const wanted = all ? mirrorProgress.archived : Math.max(collection.limit, records.length) + loadStep
    // A cleared saved copy stays cleared.
    request = { ...collection, persist: !!dataset?.checkpointId, limit: Math.min(browserLimit, wanted) }
    pendingLink = undefined
    refreshStatus = ''
    // Added rows come from the archive, so an earlier check now covers only some of the collection.
    const { verified } = mirrorProgress
    mirrorProgress = { ...mirrorProgress, verified: verified && { ...verified, beforeMore: true } }
    void collect(true)
    // The button goes away while loading, so move focus to the progress and its pause button.
    void focusHeading('collection-progress')
  }

  async function collect(resume = false, preview = false, via: 'api' | 'mirror' = 'api', confirmed = false) {
    if (busy || checkingCollectionCache) return
    const link = pendingLink
    const preserveSnapshot = dataset?.origin === 'snapshot' && latestScope
    if (!resume) {
      if (!source) return
      if (via === 'api' && (preview ? !canPreview : !hasPersonalKey)) {
        connectPersonalKey()
        return
      }
      const recordLimit = preview ? previewLimit : limit
      if (
        typeof recordLimit !== 'number' ||
        !Number.isInteger(recordLimit) ||
        recordLimit < 1 ||
        recordLimit > 100000
      )
        return
      if (!confirmed && recordLimit > 500 && (!needsConfirm || confirmVia !== via)) {
        needsConfirm = true
        confirmVia = via
        return
      }
      request = {
        id: crypto.randomUUID(),
        source,
        scope,
        limit: recordLimit,
        since: preview && !link ? '' : since,
        persist,
        startedAt: new Date().toISOString(),
        ...(preview ? { preview: true } : {}),
        ...(via === 'mirror' ? { via } : {}),
      }
      if (!preserveSnapshot) {
        reset()
        dataset = undefined
        stage = undefined
      }
      pendingLink = link
      mirrorProgress = undefined
      liveRows = new Map()
      collected = 0
      expected = 0
      needsConfirm = false
    }
    const current = request
    if (!current) return
    const fromMirror = current.via === 'mirror'
    if (!current.preview && !fromMirror && !hasPersonalKey) {
      connectPersonalKey()
      return
    }
    closeAnalysis()
    const run = new AbortController()
    controller = run
    runningVia = fromMirror ? 'mirror' : 'api'
    issue = ''
    entryError = ''
    busy = true
    activity = 'Preparing collection'
    try {
      const update = (event: AdapterEvent) => {
        if (controller !== run) return
        if (event.type === 'stage') {
          activeCollection = current
          dataset = event.dataset
          stage = event.stage
        } else if (event.type === 'progress') {
          collected = event.collected
          expected = event.expected ?? 0
          if (event.mirror) mirrorProgress = event.mirror
        } else if (event.type === 'activity') activity = event.message
        else issue = event.reason
      }
      const result = fromMirror
        ? await adapter.collectMirror(current, liveRows, run.signal, update, {
            resume,
            progress: mirrorProgress,
            publishDataset: !preserveSnapshot,
          })
        : await adapter.collect(current, current.preview ? 'DEMO_KEY' : key, liveRows, run.signal, update, {
            resume,
            publishDataset: !preserveSnapshot,
          })
      if (controller === run) {
        if (current.persist) hasCheckpoint = true
        if (result.complete) {
          request = undefined
          if (preserveSnapshot) {
            reset()
            activeCollection = current
            const mirror = 'mirror' in result ? (result.mirror as MirrorProgress) : undefined
            mirrorProgress = mirror
            dataset = collectionDataset(
              current,
              [...liveRows.values()],
              !!result.issue && !mirror,
              result.expected,
              mirror,
            )
            stage = 'loaded'
          }
        }
        if (dataset && link) {
          restoreSelection(link.params)
          pendingLink = result.complete ? undefined : link
          if (sameCollection(current, link.spec)) lastNavigation = navigationKey
        }
        if (dataset && (!preserveSnapshot || result.complete))
          void analyze(result.complete && !current.preview)
      }
    } catch (error) {
      if (controller === run) issue = error instanceof Error ? error.message : 'Collection failed.'
    } finally {
      if (controller === run) {
        controller = undefined
        busy = false
      }
    }
  }

  function importFile(event: Event) {
    const target = event.currentTarget as HTMLInputElement
    const file = target.files?.[0]
    target.value = ''
    if (file) readImport(file)
  }

  function readImport(file: File) {
    cancelImport()
    entryError = ''
    try {
      const worker = new Worker(new URL('./import.worker.ts', import.meta.url), { type: 'module' })
      importWorker = worker
      worker.onmessage = ({ data }: MessageEvent<{ dataset: Dataset } | { error: string }>) => {
        if (importWorker !== worker) return
        cancelImport()
        if ('error' in data) {
          entryError = data.error
          return
        }
        abandonCollection()
        issue = ''
        request = undefined
        const reopen = missingImport
        const sharedImport = importLink
        reset()
        if (reopen) localDatasetId = reopen.id
        dataset = data.dataset
        importFiles.set(localDatasetId, file)
        if (sharedImport) {
          if (sharedImport.get('version') === datasetVersion(dataset)) restoreSelection(sharedImport)
          else
            restoreIssue =
              'This file differs from the shared collection. The file was opened without the shared selection.'
          importLink = undefined
        } else if (reopen) {
          restoreSelection(new URLSearchParams(reopen.selection))
          lastNavigation = navigationKey
        }
        stage = 'loaded'
        void analyze()
      }
      const fail = () => {
        if (importWorker !== worker) return
        cancelImport()
        entryError = 'Unable to read this file.'
      }
      worker.onerror = fail
      worker.onmessageerror = fail
      worker.postMessage(file)
    } catch (error) {
      cancelImport()
      entryError = error instanceof Error ? error.message : 'Unable to read this file.'
    }
  }

  async function validate() {
    const generation = ++keyGeneration
    const candidate = keyDraft.trim()
    checking = true
    keyIssue = ''
    try {
      if (candidate === 'DEMO_KEY') throw new Error('Enter your personal API key from your GSA email.')
      if (!/^[A-Za-z0-9_-]{8,128}$/.test(candidate)) throw new Error('Enter the key from your GSA email.')
      await adapter.validateKey(candidate)
    } catch (error) {
      if (generation !== keyGeneration) return
      checking = false
      keyIssue = error instanceof Error ? error.message : 'Could not validate the API key.'
      return
    }
    if (generation !== keyGeneration) return
    checking = false
    if (key !== candidate) {
      freshnessController?.abort()
      if (busy || resolving) stopUsingKey()
    }
    key = candidate
    keyDraft = candidate
    keyShown = false
    keyAccepted = true
    connection = true
    if (refreshFor && activeCollection?.id === refreshFor) void refreshCollection()
    rememberKey()
    // The validate button goes away, so move focus from it to the result.
    await tick()
    if (document.activeElement === document.body) keyStatus?.focus()
  }

  /** Store or forget the connected key, following the checkbox. */
  function rememberKey() {
    if (!connection) return
    keyIssue = ''
    try {
      if (remember) localStorage.setItem(keyName, key)
      else localStorage.removeItem(keyName)
    } catch {
      keyIssue = 'Local storage is unavailable. Connected for this session.'
    }
  }

  function stopUsingKey() {
    freshnessController?.abort()
    // Loading from the archive uses no key.
    if (runningVia !== 'mirror') stop()
    closeAcquisition()
    resolveGeneration++
    resolving = false
  }

  function disconnect() {
    stopUsingKey()
    keyGeneration++
    checking = false
    connection = false
    refreshFor = ''
    key = ''
    keyDraft = ''
    keyShown = false
    keyAccepted = false
    keyIssue = ''
    try {
      localStorage.removeItem(keyName)
    } catch {
      keyIssue = 'Local storage is unavailable. Disconnected for this session.'
    }
  }

  let canExportSearch = $derived(
    view === 'Comments' &&
      !!query.trim() &&
      query === queryDraft &&
      !searchBusy &&
      !searchIssue &&
      !searchUnavailable &&
      !unsupportedQuery &&
      sorted.length > 0,
  )
  let exportCount = $derived(
    exportScope === 'search'
      ? canExportSearch
        ? sorted.length
        : 0
      : exportScope === 'selection'
        ? matched.length
        : records.length,
  )

  let searchExportLabel = $derived(
    canExportSearch
      ? `${sorted.length.toLocaleString()} search ${sorted.length === 1 ? 'match' : 'matches'}`
      : searchBusy || query !== queryDraft
        ? 'Search in progress'
        : searchIssue || searchUnavailable || unsupportedQuery
          ? 'Search matches unavailable'
          : 'No search matches',
  )

  function openFilters() {
    filterOpen = true
    filterDialog?.showModal()
  }

  function openExport() {
    exportScope = view === 'Comments' && queryDraft.trim() ? 'search' : filters.length ? 'selection' : 'all'
    exportDialog?.showModal()
  }

  function submitExport(event: SubmitEvent) {
    event.preventDefault()
    if (!exportCount) return
    const data = exportScope === 'search' ? sorted : exportScope === 'selection' ? matched : records
    void exportComments(data, exportFormat, exportScope)
    exportDialog?.close()
  }

  function selectView(next: typeof view) {
    if (next === view) return
    view = next
    void focusHeading(
      {
        Overview: 'overview-heading',
        Timeline: 'activity-heading',
        'Repeated messages': 'groups-heading',
        Topics: 'topic-list',
        Comments: 'comments-heading',
      }[next],
    )
  }

  async function exportComments(
    data: typeof records,
    format: 'csv' | 'json',
    scope: 'all' | 'selection' | 'search',
  ) {
    const active = dataset
    if (!active) return
    const partial = active.partial ?? false
    const context =
      active.origin === 'synthetic'
        ? undefined
        : {
            index,
            provenance: {
              ...active.provenance,
              ...(active.origin === 'snapshot'
                ? {
                    source: active.source,
                    snapshotDate: active.snapshot,
                    loadedRecords: active.records.length,
                    sourceTotal: snapshotSourceTotal(active),
                  }
                : {}),
              ...(scope === 'search'
                ? { query, mode: effectiveMode, order: sort, rankedLimit: smartMode ? 100 : undefined }
                : {}),
            },
            scope,
            partial,
          }
    const encodeInWorker = () =>
      new Promise<Blob>((resolve, reject) => {
        const worker = new Worker(new URL('./import.worker.ts', import.meta.url), { type: 'module' })
        const fail = (message: string) => {
          worker.terminate()
          reject(new Error(message))
        }
        worker.onmessage = ({ data }: MessageEvent<{ blob: Blob } | { error: string }>) => {
          if ('error' in data) return fail(data.error)
          worker.terminate()
          resolve(data.blob)
        }
        worker.onerror = () => fail('The export worker stopped.')
        worker.onmessageerror = () => fail('Could not read the export worker response.')
        try {
          worker.postMessage({ records: data, format, context })
        } catch {
          fail('Could not send the selected records to the export worker.')
        }
      })
    exportIssue = ''
    try {
      const client = analysis
      const blob =
        format === 'csv' && context && client && ready
          ? await client
              .run<string>('csv', exportRows(data, context))
              .then((csv) => exportBlob(csv, format))
              .catch(encodeInWorker)
          : await encodeInWorker()
      if (dataset?.records === active.records) download(blob, format, scope, partial)
    } catch (error) {
      if (dataset?.records === active.records)
        exportIssue = error instanceof Error ? error.message : 'The export could not be prepared.'
    }
  }

  function choose(category: Exclude<Category, 'area'>, value: string, label = value) {
    if (value) {
      if (category === 'group') inspectedGroupId = value
      apply({ category, value, label })
    } else clear(category)
  }
</script>

<a
  class="skip"
  href="#main"
  onclick={(event) => {
    event.preventDefault()
    void focusHeading('main')
  }}
>
  Skip to content
</a>
<svelte:window onkeydown={escapeMenu} />
<header class="site-header">
  <div
    class="header-inner"
    onfocusout={(event) => {
      // Tabbing past the last item closes the menu, so it does not stay over the page.
      const next = event.relatedTarget
      if (next instanceof Node && !event.currentTarget.contains(next)) menuOpen = false
    }}
  >
    <button class="brand" onclick={goHome}>Public Comment Explorer</button>
    <button
      class="menu-toggle"
      bind:this={menuToggle}
      aria-label="Menu"
      aria-expanded={menuOpen}
      aria-controls="site-menu"
      onclick={() => (menuOpen = !menuOpen)}
    >
      <Icon name="menu" />
    </button>
    {#if menuOpen}
      <!-- Covers the page, so that a tap outside only closes the menu. Escape does the same for keyboards. -->
      <button class="menu-backdrop" tabindex="-1" aria-hidden="true" onclick={closeMenu}></button>
    {/if}
    <nav id="site-menu" class={['site-nav', { menuOpen }]} aria-label="Main navigation">
      <button aria-current="page" onclick={goHome}>Explore</button>
      <button
        onclick={() => {
          closeMenu()
          savedDialog.showModal()
        }}
      >
        Saved collections
      </button>
      <button
        onclick={(event) => {
          menuOpen = false
          openInstructions(event.currentTarget)
        }}
      >
        How it works
      </button>
      <a href="./about/">About</a>
      <a class="external-nav" href="https://www.regulations.gov/">Regulations.gov</a>
      <button
        bind:this={keyToggle}
        aria-expanded={keyOpen}
        onclick={() => {
          menuOpen = false
          keyOpen = !keyOpen
          keyShown = false
          keyAccepted = false
        }}
      >
        <span class={['status-dot', { connected: connection }]}></span>{connection
          ? 'API key connected'
          : 'API key'}
      </button>
    </nav>
  </div>
</header>
<dialog
  bind:this={instructionsDialog}
  aria-labelledby="instructions-title"
  class="sheet"
  onclose={closeInstructions}
>
  <div class="sheet-head">
    <h2 id="instructions-title">How Explorer works</h2>
    <form method="dialog"><button aria-label="Close instructions">×</button></form>
  </div>
  <div class="instructions">
    <h3>What is a public comment?</h3>
    <p>
      When a federal agency proposes a rule, anyone can send it a written comment before the deadline.
      Agencies post comments on <a href="https://www.regulations.gov/" target="_blank" rel="noopener">
        Regulations.gov
      </a>, where anyone can read them.
    </p>
    <h3>What do our analyses show?</h3>
    <p>
      For a few documents with many comments, we show when comments were posted, which wording repeats, rough
      topics and the comments themselves. Large documents offer a random sample of comments to read, and the
      page says so. The analyses do not measure support or opposition, or what the public as a whole thinks.
    </p>
    <h3>How do I look up another docket?</h3>
    <p>
      Type a topic into the box on the home page, or paste a docket or document URL or ID. You can also use
      <a href="https://www.regulations.gov/search" target="_blank" rel="noopener">Regulations.gov search</a>.
      Comments load without a key from the
      <a href="https://registry.opendata.aws/mirrulations/" target="_blank" rel="noopener">
        Mirrulations archive
      </a>, a public copy of Regulations.gov. The archive can lag behind Regulations.gov, so it may miss new
      comments or still show ones that were changed or withdrawn since. If the archive lacks a docket, you can
      preview up to {demoLimit} comments without a key.
    </p>
    <h3>Checking against Regulations.gov</h3>
    <p>
      Regulations.gov is the official source. To check a loaded collection against it, or to collect from it
      directly, you need your own
      <a href="https://open.gsa.gov/api/regulationsgov/#getting-started" target="_blank" rel="noopener">
        free Regulations.gov API key
      </a>.
    </p>
  </div>
  <form method="dialog" class="sheet-actions"><button class="primary">Got it</button></form>
</dialog>
<dialog bind:this={savedDialog} aria-labelledby="saved-title" class="sheet">
  <div class="sheet-head">
    <h2 id="saved-title">Saved collections</h2>
    <form method="dialog"><button aria-label="Close saved collections">×</button></form>
  </div>
  {#if hasCheckpoint}
    <button
      class="primary"
      disabled={busy}
      onclick={() => {
        savedDialog.close()
        void openSavedCollection()
      }}
    >
      Open saved collection
    </button>
  {:else}
    <p class="muted">No collection is saved on this device.</p>
  {/if}
  <button
    onclick={() => {
      savedDialog.close()
      fileInput.click()
    }}
  >
    Import CSV / JSON
  </button>
</dialog>

<main id="main" tabindex="-1" style:--sticky-offset={`${stickyHeight + 12}px`}>
  <input
    type="file"
    hidden
    accept=".csv,.json,text/csv,application/json"
    bind:this={fileInput}
    onchange={importFile}
  />
  {#if keyOpen}
    <section class="connection" aria-label="API connection">
      <div class="connection-head">
        <h2>API connection</h2>
        <button type="button" bind:this={keyClose} onclick={() => void closeConnection()}>Close</button>
      </div>
      {#if !connection}
        <p>Register for a free key, verify your email, then copy the key from your GSA email.</p>
        {#if refreshFor}<p>Enter a personal API key to refresh this collection.</p>{/if}
        <p><a href="https://open.gsa.gov/api/regulationsgov/">Get a key from GSA</a></p>
      {/if}
      <form
        class="controls"
        onsubmit={(event) => {
          event.preventDefault()
          void validate()
        }}
      >
        <div class="key-field">
          <label for="api-key">API key</label>
          <div>
            <input
              id="api-key"
              type={keyShown ? 'text' : 'password'}
              value={keyDraft}
              oninput={(event) => (keyDraft = event.currentTarget.value)}
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              required
            />
            <button
              type="button"
              aria-label={keyShown ? 'Hide key' : 'Show key'}
              title={keyShown ? 'Hide key' : 'Show key'}
              onclick={() => (keyShown = !keyShown)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z" />
                <circle cx="12" cy="12" r="3" />
                {#if keyShown}<path d="m4 4 16 16" />{/if}
              </svg>
            </button>
          </div>
        </div>
        <label class="check">
          <input type="checkbox" bind:checked={remember} onchange={rememberKey} /> Remember API key on this device
        </label>
        {#if !connection || checking || keyDraft.trim() !== key}
          <button disabled={checking} class="primary">
            {#if checking}<LoadingIndicator />{/if}
            {checking ? 'Checking…' : 'Validate key'}
          </button>
        {/if}
        {#if connection}<button type="button" onclick={disconnect}>Disconnect</button>{/if}
      </form>
      <div role="status">
        {#if connection && !checking && !keyIssue}
          {#if keyDraft.trim() !== key}
            <p class="muted">Your current key stays connected until you validate the new one.</p>
          {:else if keyAccepted}
            <SuccessMessage
              bind:element={keyStatus}
              ondone={() => {
                // Focus must not be lost with the message.
                if (document.activeElement === keyStatus) keyClose?.focus()
                keyAccepted = false
              }}
            >
              Your key works and is connected. You can now load comments from Regulations.gov.
            </SuccessMessage>
          {/if}
        {/if}
      </div>
      {#if keyIssue}<p role="alert" class="notice">{keyIssue}</p>{/if}
    </section>
  {/if}
  {#if hasCheckpoint}
    <button class="link" onclick={() => void clearLocalData()} disabled={busy}>Clear saved collection</button>
  {/if}
  {#if storeIssue}<p role="alert" class="notice">{storeIssue}</p>{/if}
  {#if exportIssue}<p role="alert" class="notice">{exportIssue}</p>{/if}
  {#if importWorker}<p role="status" class="notice"><LoadingIndicator />Importing comments…</p>{/if}
  {#if snapshotLoading}<p role="status" class="notice"><LoadingIndicator />Opening analysis…</p>{/if}
  {#if snapshotError}<p role="alert" class="notice">{snapshotError}</p>{/if}
  {#if entryError}<p role="alert" class="notice">{entryError}</p>{/if}

  {#if missingImport && !importWorker}
    <p class="notice" role="status">Reopen your local file to restore this selection.</p>
  {/if}
  {#if !dataset}
    <section class="hero" id="find-regulation">
      <h1>Explore public comments on federal rules</h1>
      <p class="hero-guide">
        <button id="open-help" class="link" onclick={(event) => openInstructions(event.currentTarget)}>
          New to public comments?
        </button>
      </p>
      {#if pendingLink}
        <p role="status">
          {#if checkingCollectionCache}<LoadingIndicator />{/if}
          {checkingCollectionCache
            ? 'Checking for a saved collection…'
            : `Download comments for ${pendingLink.spec.source.id} to open this shared selection.`}
        </p>
      {/if}
      <form
        class="open-form"
        onsubmit={(event) => {
          event.preventDefault()
          void resolve()
        }}
      >
        <label>
          <span>Search by topic, or enter a docket ID or Regulations.gov URL</span>
          <input
            id="docket-reference"
            bind:value={input}
            placeholder="Try “grazing” or BLM-2026-0298"
            oninput={() => {
              if (latestScope || pendingLink) {
                limit = 500
                since = ''
              }
              latestScope = false
              pendingLink = undefined
              checkingCollectionCache = false
              resolveGeneration++
              resolving = false
              source = undefined
              needsConfirm = false
              topicQuery = undefined
              entryError = ''
            }}
            required
          />
        </label>
        <button type="submit" class="primary" disabled={resolving || busy}>
          {#if resolving}<LoadingIndicator />{/if}
          {resolving ? 'Finding regulation…' : 'Search →'}
        </button>
      </form>
      {#if !isReference(input) && normalizeTerm(input).length >= 2}
        <TopicSearch
          term={input}
          submitted={topicQuery}
          apiKey={key || 'DEMO_KEY'}
          personalKey={hasPersonalKey}
          busy={busy || snapshotLoading}
          open={(id) => {
            keepSearch()
            void openSnapshot(undefined, id)
          }}
          load={(id) => {
            keepSearch()
            // A lookup stays on the home page, so give Back an entry to return to.
            history.pushState(history.state, '')
            input = id
            void resolve()
          }}
          onconnect={connectPersonalKey}
        />
      {/if}
      <p class="hero-search-help small">
        You can also
        <a href="https://www.regulations.gov/search" target="_blank" rel="noopener">
          search Regulations.gov directly
        </a>.
      </p>
      <div class="hero-links">
        <button class="link" onclick={() => fileInput.click()}>Import data</button>
        {#if !sample}<button class="link" onclick={() => openExample()}>Try a sample</button>{/if}
      </div>
      {#if importLink}
        <p class="notice" role="status">Import the matching CSV or JSON file to open this shared view.</p>
      {/if}
      {#if source}
        <div class="resolved">
          <h3>{source.title}</h3>
          <p><a href={source.url}>Open official {source.kind}</a></p>
          {#if source.officialSummary}<DocketSummary summary={source.officialSummary} />{/if}
          {#if mirrorOffered}<SourceChoice bind:value={loadFrom} disabled={busy} />{/if}
          {#if mirrorOffered && loadFrom === 'api'}
            <p class="muted" role="status">
              Regulations.gov has the most current comments but is slower. Each comment takes one request, and
              a key allows about {requestsPerHour.toLocaleString()} an hour.
              {#if !latestScope}A limited load takes the first comments listed. It is not a random sample.{/if}
            </p>
          {:else if mirrorOffered}
            {const total = $derived(archiveStatus?.count)}
            {const wanted = $derived(typeof limit === 'number' ? limit : 0)}
            <p class="muted" role="status">
              The Mirrulations archive, a public copy of Regulations.gov, has
              {total === undefined
                ? 'this regulation.'
                : `${total.toLocaleString()} ${total === 1 ? 'comment' : 'comments'} in this docket${archiveStatus?.updated ? ` (archive last updated ${formatDay(archiveStatus.updated, 'short')})` : ''}.`}
              No key is needed.
              {#if latestScope}
                All comments on this document will load.
              {:else if total !== undefined && scope === 'document'}
                A partial load is a random sample of this document's comments.
              {:else if total !== undefined && total <= wanted}
                {since ? 'Every comment posted on or after that date will load.' : 'All of them will load.'}
              {:else if total !== undefined && wanted}
                This loads a random sample of up to {wanted.toLocaleString()}.
              {/if}
            </p>
          {:else if archiveStatus}
            <p class="muted" role="status">
              {archiveStatus.status === 'failed'
                ? 'The Mirrulations archive could not be reached.'
                : 'The Mirrulations archive has no comments for this regulation.'}
              You can collect from Regulations.gov.
            </p>
          {/if}
          {#if !hasPersonalKey && !mirrorOffered}<p class="muted">
              {canPreview
                ? `Preview up to ${previewLimit} comments without a key. The request limit may give you fewer.`
                : 'This collection requires a personal Regulations.gov API key.'}
            </p>{/if}
          <form
            onsubmit={(event) => {
              event.preventDefault()
              if (mirrorOffered && loadFrom === 'mirror') void collect(false, false, 'mirror')
              else if (hasPersonalKey) void collect()
            }}
          >
            {#if latestScope}
              <p class="muted">
                Collect all available public comments for this document.
                {mirrorOffered && loadFrom === 'mirror' ? '' : 'A personal API key is required.'}
                Collections above the browser limit of 100,000 comments remain partial.
              </p>
            {/if}
            {#snippet options()}
              <details class="load-options" bind:open={optionsOpen}>
                <summary>Options · {optionsSummary}</summary>
                <div class="controls">
                  <label>
                    Collection scope <select
                      disabled={latestScope}
                      bind:value={scope}
                      onchange={() => (needsConfirm = false)}
                    >
                      <option value="docket">Whole docket</option>{#if source?.kind === 'document'}<option
                          value="document"
                        >
                          This document
                        </option>{/if}
                    </select>
                  </label>
                  {#if !latestScope && (mirrorOffered || hasPersonalKey || pendingLink)}<label>
                      Comment limit <input
                        type="number"
                        min="1"
                        max={browserLimit}
                        bind:value={limit}
                        oninput={() => (needsConfirm = false)}
                        oninvalid={revealOptions}
                        required
                      />
                    </label>
                    <label>
                      Posted on or after <input
                        type="date"
                        bind:value={since}
                        oninput={() => (needsConfirm = false)}
                        oninvalid={revealOptions}
                      />
                    </label>{/if}
                </div>
                <label class="check">
                  <input type="checkbox" bind:checked={persist} /> Keep collection progress on this device
                </label>
              </details>
            {/snippet}
            {#snippet confirmation()}
              {#if needsConfirm && typeof limit === 'number'}<p class="notice" role="status">
                  {confirmVia === 'mirror'
                    ? scope === 'document'
                      ? `Finding up to ${limit.toLocaleString()} comments on this document may mean checking ${archiveStatus?.count === undefined ? 'every comment in the docket' : `up to ${(archiveStatus.files ?? archiveStatus.count).toLocaleString()} files, ${loadTime(archiveStatus.files ?? archiveStatus.count)}`}.`
                      : `Loading up to ${limit.toLocaleString()} comments may take ${loadTime(filesFor(limit))}.`
                    : latestScope
                      ? 'A full collection may take time and use substantial API quota and device storage.'
                      : `A collection of ${limit.toLocaleString()} comments may take time and use substantial API quota.`}
                </p>{/if}
            {/snippet}
            {#if mirrorOffered}
              {@render options()}
              <div class="controls">
                {#if loadFrom === 'mirror' || hasPersonalKey}
                  <button
                    class="primary"
                    disabled={busy || checkingCollectionCache || (loadFrom === 'mirror' && !archiveStatus)}
                  >
                    {needsConfirm && confirmVia === loadFrom ? 'Confirm load' : 'Load comments'}
                  </button>
                {:else}
                  <button type="button" class="primary" onclick={connectPersonalKey}>Connect API key</button>
                {/if}
                {#if loadFrom === 'mirror' && !latestScope && archiveStatus?.count !== undefined && typeof limit === 'number' && archiveStatus.count > limit && limit < browserLimit}
                  <button
                    type="button"
                    disabled={busy || checkingCollectionCache}
                    onclick={() => {
                      limit = Math.min(browserLimit, archiveStatus?.count ?? browserLimit)
                      void collect(false, false, 'mirror', true)
                    }}
                  >
                    Load all {scope === 'document' ? 'on this document' : 'comments'} ({loadTime(
                      archiveStatus.files ?? archiveStatus.count,
                    )})
                  </button>
                {/if}
              </div>
              {#if confirmVia === loadFrom}{@render confirmation()}{/if}
            {:else}
              {@render options()}
              {@render confirmation()}
              <div class="controls">
                {#if hasPersonalKey}
                  <button class="primary" disabled={busy || checkingCollectionCache}>
                    {needsConfirm ? 'Confirm collection' : 'Collect comments'}
                  </button>
                {:else}
                  {#if canPreview}
                    <button
                      class="primary"
                      type="button"
                      disabled={busy || checkingCollectionCache}
                      onclick={() => void collect(false, true)}
                    >
                      Preview a few comments
                    </button>
                  {/if}
                  <button type="button" onclick={connectPersonalKey}>
                    Connect API key to collect comments
                  </button>
                {/if}
              </div>
            {/if}
          </form>
        </div>
      {/if}
    </section>
    {#if sample}
      <section class="featured-analysis" aria-label="Sample analysis">
        <div class="featured-heading">
          <span class="tag">Synthetic example</span>
          <h2>{sample.title}</h2>
        </div>
        <div class="featured-details">
          <p>{sample.records.length} fictional comments · No API key needed</p>
          <button class="primary" onclick={() => openExample()}>Open example</button>
        </div>
        <ActivityPreview
          records={sample.records}
          openPeak={(day) => {
            openExample()
            choose('date', `posted/${day}/${day}`, dateFilterLabel('posted', day))
            showComments()
          }}
        />
      </section>
    {/if}
    <Discovery
      open={(id) => void openSnapshot(undefined, id)}
      load={(id) => {
        input = id
        void resolve()
        document.getElementById('find-regulation')?.scrollIntoView()
      }}
      bind:showSyntheticExample
      returnTo={homeScroll}
      busy={busy || snapshotLoading}
    />
  {/if}

  {#if busy || issue}
    {const isPreview = $derived(request?.preview ?? activeCollection?.preview)}
    <section class="progress" aria-label="Collection progress" id="collection-progress" tabindex="-1">
      {#if busy}
        <p role="status">
          <LoadingIndicator />
          {mirrorProgress?.checked && (request ?? activeCollection)?.via === 'mirror'
            ? `${collected.toLocaleString()} loaded · ${(request ?? activeCollection)?.scope === 'document' ? `${mirrorProgress.files.toLocaleString()} files checked · ` : ''}${mirrorProgress.archived.toLocaleString()} comments in the archive`
            : expected
              ? `${collected.toLocaleString()} loaded · ${expected.toLocaleString()} API-reported public comments on this document`
              : collected
                ? loadedCommentCount
                : activity}{stage ? ` · ${stages[stage]}` : ''}
        </p>
        {#if expected}<progress max={expected} value={collected} aria-label="Comments collected"
          ></progress>{:else if mirrorProgress?.archived && request?.via === 'mirror'}<progress
            max={request.scope === 'document'
              ? mirrorProgress.archived
              : Math.min(request.limit, mirrorProgress.archived)}
            value={request.scope === 'document' ? mirrorProgress.checked : collected}
            aria-label="Comments collected"
          ></progress>{/if}
        <button onclick={stop} disabled={savingRefresh}>
          {isPreview ? 'Pause preview' : 'Pause collection'}
        </button>
      {:else}
        <p role="status">
          {dataset?.partial || isPreview ? `${loadedCommentCount} · ` : ''}{issue}
        </p>
        <div class="controls">
          {#if request}
            <button onclick={() => void collect(true)}>
              {isPreview
                ? collected
                  ? 'Resume preview'
                  : 'Retry preview'
                : collected
                  ? 'Resume collection'
                  : 'Retry collection'}
            </button>
          {/if}
          {#if isPreview && (dataset?.source || request?.source.url)}
            <a href={dataset?.source || request?.source.url}>Continue reading on Regulations.gov</a>
          {/if}
          {#if dataset}<button class="link" onclick={showComments}>Search collected comments</button>{/if}
        </div>
      {/if}
    </section>
  {/if}

  {#if analysisBusy || analysisIssue || heavyOffer}
    <section class="progress" aria-label="Analysis progress">
      {#if analysisBusy}
        <p role="status"><LoadingIndicator />{analysisBusy}</p>
        <button onclick={stopAnalysis}>Stop analysis</button>
      {:else}
        {#if analysisIssue}<p role="status">{analysisIssue}</p>{/if}
        {#if heavyOffer}
          <p>Smart search and topics use a roughly 23 MB model and process distinct text locally.</p>
          <button onclick={() => void runSemantic()}>Run Smart search and topics</button>
        {:else if !ready && dataset?.origin !== 'snapshot'}
          <button onclick={() => void analyze()}>Restart analysis</button>
        {/if}
      {/if}
    </section>
  {/if}
  {#if dataset}
    {#if pendingAnalysis}
      <p class="notice small" role="status">
        The shared selection requires analysis of this collection.
        <button class="link" onclick={() => (pendingAnalysis = undefined)}>Continue without it</button>
      </p>
    {/if}
    {#if restoreIssue}<p class="notice" role="status">{restoreIssue}</p>{/if}
    {#if unavailableSelection}
      <p class="notice" role="status">
        A selected group, topic, or message is unavailable in these comments.
      </p>
    {/if}
    <section class="dataset-head">
      <div class="dataset-copy">
        <div class="breadcrumb">
          <button class="link" onclick={goHome}>Explore</button><span aria-hidden="true">/</span><span>
            Collection
          </span>
        </div>
        <h1 class={{ slim: view !== 'Overview' }}>{dataset.title}</h1>
        <DocketFacts {dataset} />
        {#if view === 'Overview' && dataset.officialSummary}
          <DocketSummary summary={dataset.officialSummary} clamp />
        {/if}
        <div class="provenance-row">
          <!-- Coverage is in the filter bar. Only a sample's published total is not repeated there. -->
          {#if view === 'Overview' || (!full && (dataset.origin !== 'snapshot' || coverageKind !== 'complete'))}
            <p class="provenance">
              <span class="provenance-dot" aria-hidden="true"></span>
              {dataset.origin === 'synthetic'
                ? 'Synthetic example'
                : dataset.origin === 'live'
                  ? activeCollection?.preview
                    ? 'Free preview'
                    : 'Current collection'
                  : dataset.origin === 'snapshot'
                    ? 'Published snapshot'
                    : 'Local import'}
              {#if !full && coverageKind !== 'complete' && snapshotCoverage}· {snapshotCoverage}{/if}
              {#if dataset.origin === 'live' && expected}
                · {expected.toLocaleString()} API-reported public comments on this document
              {/if}{#if dataset.snapshot}
                <span>· <time datetime={dataset.snapshot}>{formatDay(dataset.snapshot, 'short')}</time></span>
              {/if}{dataset.partial && !full ? ' · Partial collection' : ''}
            </p>
          {/if}
          {#if view === 'Overview' && dataset.origin !== 'import'}
            <details class="dataset-details" bind:open={aboutOpen}>
              <summary>About this dataset</summary>
              <p class="small muted">{readableDates(dataset.description)}</p>
              {#if mirrorProgress?.verified && activeCollection?.via === 'mirror' && !mirrorProgress.verified.beforeMore && mirrorProgress.verified !== newCheck}
                <p class="small muted">{describeCheck(mirrorProgress.verified)}</p>
              {/if}
              {#if full}
                <ul class="small muted">
                  <li>
                    Every comment was counted: {comments(full.comments)}, of which
                    {full.analyzed.toLocaleString()} were compared for wording and topics.
                    {records.length < full.comments
                      ? `${records.length.toLocaleString()} are here to read.`
                      : ''}
                  </li>
                  <li>
                    Source: the {full.source} archive of Regulations.gov. Collected {formatDay(
                      full.collected,
                      'short',
                    )}.
                  </li>
                  {#if full.verified}<li>
                      Checked against Regulations.gov on {formatDay(full.verified, 'short')}.
                    </li>{/if}
                  {#if full.countedOnly}<li>
                      {comments(full.countedOnly)}
                      {full.countedOnly === 1 ? 'is' : 'are'} counted but not shown, because the text contains contact
                      details or a postal address.
                    </li>{/if}
                  {#if full.analyzed < full.comments}<li>{excludedNote(full)}</li>{/if}
                  {#if full.attachmentText}<li>{attachmentNote(full)}</li>{/if}
                  {#if full.failed}<li>
                      {full.failed.toLocaleString()} archive files could not be read and are not counted.
                    </li>{/if}
                </ul>
              {/if}
              {#if dataset.origin === 'snapshot' && dataset.source && latestScope && !request && needsConfirm && !archiveStatus}
                <p role="status"><LoadingIndicator />Checking the Mirrulations archive…</p>
                <button onclick={() => (latestScope = false)}>Keep browsing</button>
              {:else if dataset.origin === 'snapshot' && latestScope && !request && needsConfirm && mirrorOffered}
                <SourceChoice bind:value={loadFrom} disabled={busy} />
                {#if loadFrom === 'mirror'}
                  <p>
                    This loads the comments on this document from a public copy of Regulations.gov, which can
                    lag behind it{archiveStatus?.updated
                      ? ` (archive last updated ${formatDay(archiveStatus.updated, 'short')})`
                      : ''}.
                    {#if archiveStatus?.count !== undefined}
                      It may take {loadTime(archiveStatus.files ?? archiveStatus.count)}.
                    {/if}
                  </p>
                {:else}
                  <p>
                    This collects the current comments on this document. Each comment takes one request, and a
                    key allows about {requestsPerHour.toLocaleString()} an hour.
                  </p>
                {/if}
                <label class="check">
                  <input type="checkbox" bind:checked={persist} /> Keep collection progress on this device
                </label>
                <div class="controls">
                  {#if loadFrom === 'mirror' || hasPersonalKey}
                    <button
                      class="primary"
                      disabled={busy}
                      onclick={() => void collect(false, false, loadFrom, true)}
                    >
                      Load comments
                    </button>
                  {:else}
                    <button class="primary" onclick={connectPersonalKey}>Connect API key</button>
                  {/if}
                  <button onclick={() => (latestScope = false)}>Keep browsing</button>
                </div>
              {:else if dataset.origin === 'snapshot' && dataset.source && latestScope && !request && needsConfirm}
                <p>
                  This collects up to 100,000 current public comments, on this document only.
                  {#if snapshotTotal !== undefined}
                    The snapshot recorded {snapshotTotal.toLocaleString()} public comments on the document.
                  {:else}
                    The current total is unavailable.
                  {/if}
                  A personal API key is required. Large collections can take time and use substantial quota and
                  storage.
                </p>
                <label class="check">
                  <input type="checkbox" bind:checked={persist} /> Keep collection progress on this device
                </label>
                <div class="controls">
                  <button
                    class="primary"
                    disabled={!key || key === 'DEMO_KEY' || busy}
                    onclick={() => void collect()}
                  >
                    Confirm collection
                  </button>
                  {#if !hasPersonalKey}
                    <button onclick={connectPersonalKey}>Connect API key</button>
                  {/if}
                  <button onclick={() => (latestScope = false)}>Keep browsing</button>
                </div>
              {:else if dataset.origin === 'snapshot' && dataset.source && !request}
                <button
                  disabled={busy}
                  onclick={() => dataset?.source && void prepareFullDocument(dataset.source)}
                >
                  Get latest comments for this document
                </button>
              {/if}
            </details>
          {/if}
        </div>
        {#if activeCollection?.via === 'mirror' && mirrorProgress && dataset.origin === 'live'}
          {const unreadable = $derived(unreadableCount(mirrorProgress))}
          {const sampled = $derived(mirrorProgress.checked < mirrorProgress.archived)}
          <p class="small muted">
            From the Mirrulations archive{mirrorProgress.updated
              ? ` (archive last updated ${formatDay(mirrorProgress.updated, 'short')})`
              : ''}.
            {#if !busy && sampled}
              It holds {mirrorProgress.archived.toLocaleString()}
              {mirrorProgress.archived === 1 ? 'comment' : 'comments'} for this docket. This partial load is a random
              sample{activeCollection.scope === 'document' ? " of this document's comments" : ''}.
            {/if}
            {#if mirrorProgress.withdrawn}
              Withdrawn comments left out: {mirrorProgress.withdrawn.toLocaleString()}.
            {/if}
            {#if unreadable}Comments that could not be read: {unreadable.toLocaleString()}.{/if}
          </p>
          <div role="status">
            {#if mirrorProgress.verified?.beforeMore}
              <p class="small muted">{describeCheck(mirrorProgress.verified)}</p>
            {:else if newCheck && mirrorProgress.verified === newCheck}
              <SuccessMessage ondone={() => (newCheck = undefined)}>{describeCheck(newCheck)}</SuccessMessage>
            {/if}
          </div>
          {#if !busy && !request}
            {#if sampled && records.length < browserLimit}
              <div class="controls">
                <button disabled={checkRunning} onclick={() => loadMore(false)}>Load {loadStep} more</button>
                <button disabled={checkRunning} onclick={() => loadMore(true)}>
                  Load all ({loadTime(remainingFiles(mirrorProgress))})
                </button>
              </div>
            {/if}
            {#key activeCollection.id}
              <CheckPanel
                collection={activeCollection}
                rows={() => liveRows}
                progress={mirrorProgress}
                apiKey={hasPersonalKey ? key : ''}
                bind:running={checkRunning}
                onconnect={connectPersonalKey}
                onapply={applyCheck}
              />
            {/key}
          {/if}
        {/if}
        {#if activeCollection && activeCollection.via !== 'mirror' && dataset.origin === 'live'}
          <p class="small muted">
            Loaded directly from Regulations.gov, the official source{activeCollection.preview
              ? ''
              : ', so there is no archive copy to check'}.
          </p>
        {/if}
        {#if view === 'Overview' && dataset.origin === 'import'}
          <p class="small muted">{readableDates(dataset.description)}</p>
        {/if}
        {#if activeCollection?.preview && !busy}
          <button onclick={() => void collectMoreFromPreview()}>
            {hasPersonalKey ? 'Set up a larger collection' : 'Connect an API key to collect more'}
          </button>
        {/if}
        {#if activeCollection && !activeCollection.preview}
          <div class="controls refresh-controls">
            <button disabled={busy || checkRunning} onclick={() => void refreshCollection()}>
              Refresh data
            </button>
            <span role="status">{refreshStatus || (updatesAvailable ? 'Updates available' : '')}</span>
            {#if activeCollection.via === 'mirror' && mirrorProgress?.verified}
              <span class="small muted">Refreshing drops the results of the check.</span>
            {/if}
          </div>
          {#if refreshIssue}<p role="alert">{refreshIssue}</p>{/if}
        {/if}
      </div>
    </section>

    <div class="view-switch" bind:offsetHeight={stickyHeight}>
      <div class="workspace-toolbar">
        <nav class="analysis-tabs" aria-label="Analysis views" {@attach trackMobileToolbarScroll}>
          {#each views as name, i (name)}
            <button aria-current={view === name ? 'page' : undefined} onclick={() => selectView(name)}>
              <span class="desktop-view-name">
                {name === 'Repeated messages' ? 'Repeated wording' : name}
              </span>
              <span class="mobile-view-name">
                <Icon name={viewIcons[i]} />
                {mobileViewNames[i]}
              </span>
            </button>
          {/each}
        </nav>
        <div class="controls workspace-actions">
          <button class="share-button" disabled={busy || !!pendingAnalysis} onclick={openShare}>Share</button>
          <button
            class="mobile-search"
            onclick={() => {
              view = 'Comments'
              void focusHeading('comment-query')
            }}
          >
            Search
          </button>
          {#if view !== 'Comments'}
            <form
              class="toolbar-search"
              onsubmit={(event) => {
                event.preventDefault()
                commitQuery()
                view = 'Comments'
                void focusHeading('comments-heading')
              }}
            >
              <input
                type="search"
                aria-label="Search comments"
                placeholder="Search comments…"
                value={queryDraft}
                oninput={(event) => setQuery(event.currentTarget.value, true)}
              />
              <button type="submit">Search</button>
            </form>
          {/if}
          <button
            onclick={() => {
              openFilters()
            }}
          >
            Filters{filters.length ? ` · ${filters.length}` : ''}
          </button>
          <button onclick={openExport}>Export</button>
        </div>
      </div>
      <div
        class={['filters', { 'many-filters': filters.length + Number(!!query && view === 'Comments') > 1 }]}
        aria-label="Active filters"
      >
        <strong aria-live="polite">
          {whole && records.length < whole.comments
            ? `${records.length.toLocaleString()} to read · totals cover ${comments(whole.comments)}`
            : `${matched.length.toLocaleString()} of ${records.length.toLocaleString()} ${sampled ? 'sampled' : 'loaded'} ${records.length === 1 ? 'comment' : 'comments'}`}
        </strong>
        {#if query && view === 'Comments'}
          <button
            class="chip"
            onclick={() => setQuery('')}
            aria-label={`Remove search: Comment search · ${query}`}
          >
            Comment search · {query} ×
          </button>
        {/if}
        {#each filters as filter, i (filter.category)}
          {const label = $derived(
            filter.category === 'topic' && dataset?.topics.some((item) => item.id === filter.value)
              ? topicLabel(dataset, filter.value)
              : filter.label,
          )}
          <button
            class={['chip', { 'latest-filter': i === filters.length - 1 }]}
            aria-label={`Remove ${filter.category} filter: ${label}`}
            onclick={() => clear(filter.category)}
          >
            {label} <span aria-hidden="true">×</span>
          </button>
        {/each}
        {#if filters.length}<button class="link" onclick={() => clear()}>Clear filters</button>{/if}
      </div>
    </div>

    <dialog bind:this={exportDialog} aria-labelledby="export-title" class="sheet">
      <div class="sheet-head">
        <h2 id="export-title">Export comments</h2>
        <form method="dialog"><button aria-label="Close export">×</button></form>
      </div>
      {#if full}
        <p class="muted small">
          {fullCoverage(full, records.length)}. This export holds only the comments you can read here.
        </p>
      {:else if snapshotCoverage}
        <p class="muted small">{snapshotCoverage}. This export covers the snapshot comments loaded here.</p>
      {:else if activeCollection?.preview}
        <p class="muted small">This export covers comments loaded in the free preview.</p>
      {:else if dataset.partial}<p class="muted small">This is a partial collection.</p>{/if}
      {#if view !== 'Comments' && query.trim()}
        <p class="small muted">To export search matches for “{query}”, open Comments.</p>
      {/if}
      <form class="export-form" onsubmit={submitExport}>
        <fieldset>
          <legend>Choose comments</legend>
          {#if view === 'Comments' && queryDraft.trim()}
            <label class="check">
              <input type="radio" bind:group={exportScope} value="search" disabled={!canExportSearch} />
              {searchExportLabel} · “{queryDraft}”
            </label>
          {/if}
          {#if filters.length}
            <label class="check">
              <input type="radio" bind:group={exportScope} value="selection" disabled={!matched.length} />
              {comments(matched.length)} matching filters
            </label>
            <p class="small muted">{filters.map((filter) => filter.label).join(' · ')}</p>
          {/if}
          <label class="check">
            <input type="radio" bind:group={exportScope} value="all" disabled={!records.length} />
            {records.length.toLocaleString()} loaded {records.length === 1 ? 'comment' : 'comments'}
          </label>
        </fieldset>
        <label>
          Format
          <select bind:value={exportFormat}>
            <option value="csv">CSV</option>
            <option value="json">JSON</option>
          </select>
        </label>
        <button class="primary" disabled={!exportCount}>
          Download {comments(exportCount)}
        </button>
      </form>
    </dialog>
    <dialog
      bind:this={filterDialog}
      aria-labelledby="filter-title"
      class="sheet filter-options"
      onclose={() => (filterOpen = false)}
    >
      <div class="sheet-head">
        <h2 id="filter-title">Filter comments</h2>
        <form method="dialog"><button aria-label="Close filters">×</button></form>
      </div>
      {#if filterOpen}
        {#if filters.length > 1 || (filters.length && query && view === 'Comments')}
          <div class="controls active-filter-list" aria-label="Remove active filters">
            {#if query && view === 'Comments'}
              <button class="chip" onclick={() => setQuery('')}>Search · {query} ×</button>
            {/if}
            {#each filters as filter (filter.category)}
              <button class="chip" onclick={() => clear(filter.category)}>{filter.label} ×</button>
            {/each}
          </div>
        {/if}
        <p class="muted small">Filters intersect. Choosing another value in the same category replaces it.</p>
        <div class="controls">
          <label>
            Posted date <input
              type="date"
              value={postedDay}
              onchange={(event) => {
                const day = event.currentTarget.value
                choose('date', day ? `posted/${day}/${day}` : '', dateFilterLabel('posted', day))
              }}
            />
          </label>
          <label>
            Topic <select
              value={topicFilter ?? ''}
              onchange={(event) => {
                const id = event.currentTarget.value
                if (id) topic(id)
                else clear('topic')
              }}
            >
              <option value="">
                Any topic
              </option>{#if dataset.topics.length}{#each [...dataset.topics.map((item) => item.id), unassigned] as id (id)}<option
                    value={id}
                  >
                    {topicLabel(dataset, id)}
                  </option>{/each}{/if}
            </select>
          </label>
          <label>
            Repeated-text group <select
              value={filters.find((filter) => filter.category === 'group')?.value ?? ''}
              onchange={(event) =>
                choose('group', event.currentTarget.value, `Group · ${event.currentTarget.value}`)}
            >
              <option value="">Any group</option>
              {#each dataset.messages.filter((message) => message.groupId) as message (message.representative)}
                <option value={message.groupId}>
                  {quote(byId.get(message.representative)?.text ?? message.representative, quoteContext, 65)}
                </option>
              {/each}
            </select>
          </label>
          <label>
            Parent document <select
              value={filters.find((filter) => filter.category === 'parent')?.value ?? ''}
              onchange={(event) => choose('parent', event.currentTarget.value)}
            >
              <option value="">
                Any document
              </option>{#each [...new Set(records.flatMap((record) => record.parent ?? []))].sort() as id (id)}<option
                  value={id}
                >
                  {id}
                </option>{/each}
            </select>
          </label>
          <label>
            Organization <select
              value={filters.find((filter) => filter.category === 'organization')?.value ?? ''}
              onchange={(event) => choose('organization', event.currentTarget.value)}
            >
              <option value="">
                Any organization
              </option>{#each [...new Set(records.flatMap((record) => record.organization ?? []))].sort() as name (name)}<option
                  value={name}
                >
                  {name}
                </option>{/each}
            </select>
          </label>
          <label>
            Attachments <select
              value={filters.find((filter) => filter.category === 'attachment')?.value ?? ''}
              onchange={(event) =>
                choose(
                  'attachment',
                  event.currentTarget.value,
                  event.currentTarget.value === 'yes' ? 'Has attachments' : 'Zero attachments',
                )}
            >
              <option value="">Any attachment status</option><option value="yes">
                Has attachments
              </option><option value="no">Zero attachments</option>
            </select>
          </label>
        </div>
      {/if}
      {#if view === 'Comments' && queryDraft.trim()}
        <p class="small muted">
          {matched.length.toLocaleString()}
          {matched.length === 1 ? 'comment matches' : 'comments match'} these filters before search.
        </p>
      {/if}
      <div class="sheet-actions">
        <button class="link" onclick={() => clear()}>Clear filters</button>
        {#if queryDraft && filters.length}
          <button
            class="link"
            onclick={() => {
              setQuery('')
              clear()
            }}
          >
            Reset search and filters
          </button>
        {/if}
        <form method="dialog">
          <button class="primary">
            {#if view === 'Comments' && queryDraft.trim()}
              View search results
            {:else}
              View {comments(matched.length)}
            {/if}
          </button>
        </form>
      </div>
    </dialog>
    <dialog bind:this={shareDialog} aria-labelledby="share-title" class="sheet">
      <div class="sheet-head">
        <h2 id="share-title">Share this view</h2>
        <form method="dialog"><button aria-label="Close share">×</button></form>
      </div>

      <div class="share-context">
        <h3>{dataset.title}</h3>
        <p>
          {view === 'Repeated messages' ? 'Repeated wording' : view}{dataset.snapshot
            ? ` · ${formatDay(dataset.snapshot, 'short')}`
            : ''}
        </p>
        {#if filters.length}<p>{filters.map((filter) => filter.label).join(' · ')}</p>{/if}
        {#if query}<p>Search: {query}</p>{/if}
        <p class="small muted">
          {matched.length.toLocaleString()} of {records.length.toLocaleString()}
          {full
            ? 'comments available to read'
            : `loaded ${records.length === 1 ? 'comment' : 'comments'}`}{dataset.partial && !full
            ? ' · Partial collection'
            : ''}
          {#if view === 'Topics' || view === 'Overview'}
            · {distinct ? 'Distinct messages' : 'Comments with text'}{/if}
        </p>
        {#if view === 'Comments' && query.trim() && query === queryDraft && !searchBusy && !searchIssue && !searchUnavailable && !unsupportedQuery}
          <p class="small muted">
            {returned.length.toLocaleString()}
            {smartMode
              ? `ranked ${returned.length === 1 ? 'comment' : 'comments'}`
              : `search ${returned.length === 1 ? 'match' : 'matches'}`}
          </p>
        {/if}
        {#if dataset.source}<p class="small"><a href={dataset.source}>Official source</a></p>{/if}
      </div>
      <label>
        Selection link <input readonly value={shareLink} onfocus={(event) => event.currentTarget.select()} />
      </label>
      <button class="primary copy-link" onclick={() => void copySelectionLink()}>Copy link</button>
      <p role="status" class="small">{shareStatus}</p>
      <p class="small muted">
        {dataset.origin === 'import'
          ? 'Recipients need the matching file. Search text and filters or selections that use values from the file’s comments are omitted.'
          : 'Recipients may need to load the matching dataset to reproduce this view.'}
      </p>
    </dialog>

    {#if full && records.length < full.comments && (filters.length || (view === 'Comments' && query))}
      <p class="small muted">
        Filters and search work on the {records.length.toLocaleString()} comments you can read here, a random sample.
        Clear them to see totals for all {comments(full.comments)}.
      </p>
    {/if}
    {#if filters.length && !matched.length}
      <p class="notice" role="status">
        No {sampled || 'loaded '}comments match these filters.
        <button class="link" onclick={() => clear()}> Clear filters </button>
      </p>
    {/if}

    {#if view === 'Overview' || view === 'Timeline'}
      <section
        aria-label={view}
        class={[
          'view',
          {
            'overview-grid': view === 'Overview',
            'evidence-first':
              view === 'Overview' &&
              matched.length > 0 &&
              (inline < 4 || (stage !== 'topics' && matched.length <= 10)),
          },
        ]}
      >
        {#if view === 'Overview'}
          {#if settling}
            <section class="panel editorial-summary" aria-labelledby="overview-heading">
              <h2 id="overview-heading" tabindex="-1">Loading comments</h2>
              <p>
                {busy && request
                  ? `${comments(collected)} so far.`
                  : `${comments(records.length)} loaded. Findings appear once they have been compared.`}
              </p>
            </section>
          {:else if findings[0]}
            {const headline = $derived(findings[0])}
            <section class="panel editorial-summary" aria-labelledby="overview-heading">
              {#if whole}
                <p class="finding-context">Across all {comments(whole.comments)}</p>
              {:else if filters.length}
                <p class="finding-context">
                  Filtered selection · {matched.length.toLocaleString()}
                  {sampled}{matched.length === 1 ? 'comment' : 'comments'}
                </p>
              {:else if dataset.origin !== 'snapshot'}
                <p class="finding-context">{dataset.partial ? 'Partial collection' : 'In this collection'}</p>
              {/if}
              <h2 id="overview-heading" tabindex="-1">{headline.text}</h2>
              {#if headline.excerpt}<blockquote>“{headline.excerpt}”</blockquote>{/if}
              {#if headline.family === 'wording'}
                <p class="small muted">Similar wording alone cannot establish coordination or intent.</p>
              {/if}
              {@render findingAction(headline)}
            </section>
          {:else}
            <section class="overview-intro">
              <h2 id="overview-heading" tabindex="-1">Collection summary</h2>
              <p class="small muted">
                {matched.length.toLocaleString()}
                {sampled || (filters.length ? 'selected ' : 'loaded ')}{matched.length === 1
                  ? 'comment'
                  : 'comments'}.
              </p>
            </section>
          {/if}
          {#if quotes.length}<QuoteCard {quotes} records={byId} />{/if}
        {/if}
        <Timeline
          records={timelineBasis}
          {dataset}
          {index}
          {apply}
          {grouped}
          analysis={ready && dataset.origin !== 'snapshot' ? analysis : undefined}
          bind:options={timeline}
          selectedDate={dateFilter}
          undoDate={() => clear('date')}
          selectedCount={matched.length}
          filtered={filters.some((filter) => filter.category !== 'date')}
          showComments={browseSelection}
          compact={view === 'Overview'}
        />
        {#if view === 'Overview'}
          {#if findings.length > 1 && !settling}
            <section class="panel supporting-findings" aria-labelledby="supporting-heading">
              <h2 id="supporting-heading">Other findings</h2>
              {#each findings.slice(1) as finding (finding.id)}
                <article>
                  <p>{finding.text}</p>
                  {@render findingAction(finding)}
                </article>
              {/each}
            </section>
          {/if}
          <div class="overview-stories">
            <section class="panel">
              <div class="module-head">
                <h2>What themes appear?</h2>
                <button class="link" onclick={() => selectView('Topics')}>View topics →</button>
              </div>
              {#if whole}
                {const total = $derived(distinct ? whole.distinct : whole.analyzed)}
                {#if whole.topics.length}
                  <p class="muted small">
                    Primary topics across all comments. Shares use {total.toLocaleString()}
                    {distinct ? 'distinct messages' : 'comments with text'}.
                  </p>
                  <ul class="topic-preview-list">
                    {#each [...whole.topics]
                      .sort((a, b) => (distinct ? b.messages - a.messages : b.submissions - a.submissions))
                      .slice(0, 5) as item (item.id)}
                      <li>
                        <button
                          class="link"
                          onclick={() => {
                            view = 'Topics'
                            inspectedTopicId = item.id
                            selection = undefined
                            void focusHeading('topic-list')
                          }}
                        >
                          <i class="swatch" style:background={fullTopicColor(whole, item.id)}
                          ></i>{fullLabels?.get(item.id)}
                        </button>
                        <strong>
                          {(distinct ? item.messages : item.submissions).toLocaleString()} ·
                          {share(distinct ? item.messages : item.submissions, total)}
                        </strong>
                      </li>
                    {/each}
                  </ul>
                {:else}
                  <p class="empty">No clear topics were identified in the available text.</p>
                {/if}
              {:else if stage === 'topics' && rankedTopics.some((item) => item.count && item.id !== unassigned)}
                <p class="muted small">
                  Primary topics across the other active filters. Shares use {topicTotal.toLocaleString()}
                  {sampled}{distinct ? 'distinct messages' : 'comments with text'}.
                </p>
                <div class="overview-topics">
                  {#if points.length}
                    <TopicMap {dataset} {points} representatives={byId} selectedTopic={activeTopic} compact />
                  {/if}
                  <ul class="topic-preview-list">
                    {#each rankedTopics.filter((item) => item.count).slice(0, 5) as item (item.id)}
                      <li>
                        <button
                          class="link"
                          onclick={() => {
                            view = 'Topics'
                            inspectTopic(item.id)
                          }}
                        >
                          <i class="swatch" style:background={item.color}></i>{item.label}
                        </button>
                        <strong>{percent(item.count, topicTotal)}%</strong>
                      </li>
                    {/each}
                  </ul>
                </div>
              {:else}
                <p class="empty">
                  {analysisBusy
                    ? 'Analysis is in progress.'
                    : stage === 'topics'
                      ? 'No clear topics are available for the selected text.'
                      : 'Topic analysis is unavailable for this collection.'}
                </p>
                <button class="link" onclick={showComments}>Browse comments →</button>
              {/if}
            </section>
            <section class="panel">
              <div class="module-head">
                <h2>How similar is the wording?</h2>
                <button class="link" onclick={() => selectView('Repeated messages')}>View groups →</button>
              </div>
              {#if whole}
                <p class="muted small">
                  {whole.repeated.toLocaleString()} of {comments(whole.analyzed)} with text closely match at least
                  one other comment.
                </p>
                {#each [{ label: 'In a wording group', count: whole.repeated }, { label: 'Outside wording groups', count: whole.analyzed - whole.repeated }] as row (row.label)}
                  <div class="distribution-row">
                    <span>{row.label}</span>
                    <div class="rank-track" aria-hidden="true">
                      <i style:width={`${percent(row.count, whole.analyzed)}%`}></i>
                    </div>
                    <strong>{percent(row.count, whole.analyzed)}%</strong>
                  </div>
                {/each}
                {#if whole.groups[0]}
                  {const largest = $derived(whole.groups[0])}
                  <div class="finding">
                    <h3>Largest wording group</h3>
                    {#if largest.representative}
                      <blockquote>“{quote(largest.representative.text, quoteContext, 130)}”</blockquote>
                    {/if}
                    <button class="link" onclick={() => openFullGroup(largest.id)}>
                      See this group of {comments(largest.count)} →
                    </button>
                  </div>
                {/if}
              {:else if grouped && inline}
                <p class="muted small">
                  {repeats.toLocaleString()} of {inline.toLocaleString()}
                  {sampled}comments with {textLabel} belong to a repeated-wording group.
                </p>
                {#each [{ label: 'In a wording group', count: repeats }, { label: 'Outside wording groups', count: inline - repeats }] as row (row.label)}
                  <div class="distribution-row">
                    <span>{row.label}</span>
                    <div class="rank-track" aria-hidden="true">
                      <i style:width={`${percent(row.count, inline)}%`}></i>
                    </div>
                    <strong>{percent(row.count, inline)}%</strong>
                  </div>
                {/each}
                {#if !repeats}<p class="empty">No repeated wording groups found in this selection.</p>{/if}
                {#if largestGroup?.tied}
                  <p class="small muted">
                    Several wording groups tie at {comments(largestGroup.count)} each.
                  </p>
                {:else if largestGroup}
                  {const excerpt = $derived(largestGroupExample?.text)}
                  <div class="finding">
                    <h3>Largest wording group</h3>
                    {#if excerpt}<blockquote>“{quote(excerpt, quoteContext, 130)}”</blockquote>{/if}
                    <button class="link" onclick={() => largestGroup && inspectGroup(largestGroup.message)}>
                      View {comments(largestGroup.count)} →
                    </button>
                  </div>
                {/if}
              {:else}
                <p class="empty">
                  {analysisBusy
                    ? 'Wording analysis is in progress.'
                    : grouped
                      ? `There is no eligible ${textLabel} in this selection.`
                      : 'Repeated wording analysis is unavailable.'}
                </p>
              {/if}
              <p class="muted small">
                {#if whole}
                  {excludedNote(whole)} {attachmentNote(whole)}
                {:else}
                  {matched.length - inline} without eligible {textLabel} · {attachmentTotal}
                  {attachmentTotal === 1 ? 'comment' : 'comments'} with attachments. {includesAttachmentText
                    ? 'The analysis includes attachment text where it could be extracted.'
                    : attachmentsOutside}
                {/if}
              </p>
            </section>
          </div>
          <section class="source-preview">
            <div class="module-head">
              <h2>
                {whole ? 'Comments you can read' : sampled ? 'Sampled source comments' : 'Source comments'}
              </h2>
              <button class="link" onclick={browseSelection}>
                {#if whole}
                  Browse the {comments(records.length)} to read →
                {:else}
                  Browse {matched.length.toLocaleString()}
                  {sampled}comments →
                {/if}
              </button>
            </div>
            {#each matched.slice(0, 3) as record (record.id)}
              <div class="source-row">
                <time datetime={record.posted}>
                  {record.posted ? formatDay(record.posted, 'short') : 'Undated'}
                </time>
                <span>
                  {record.text
                    ? quote(record.text, quoteContext, 170)
                    : includesAttachmentText
                      ? 'No usable text.'
                      : 'Inline text unavailable.'}
                </span>
                {#if record.source}<a href={record.source}>Official record</a>{/if}
              </div>
            {/each}
          </section>
        {/if}
      </section>
    {:else if view === 'Repeated messages'}
      <section class="view" aria-label="Repeated wording">
        <h2 id="groups-heading" tabindex="-1">Repeated wording</h2>
        {#if whole}
          <FullWording
            full={whole}
            context={quoteContext}
            records={byId}
            messages={dataset.messages}
            bind:open={inspectedGroupId}
            bind:page={groupPage}
            filterGroup={(message) => {
              filterGroup(message)
              showComments()
            }}
          />
        {:else}
          <p class="muted">
            Shares use {groupDenominator}
            {sampled}comments with {textLabel} across groups. Date and other filters still apply. Group membership
            describes similar wording and cannot establish coordination or intent.
          </p>
          {#if !grouped}<p class="empty">
              Repeated-text groups are unavailable. You can still read the originals on the Comments tab.
            </p>
          {:else if !rankedGroups.length}<p class="empty">No repeated-text groups in this selection.</p>{/if}
          <div class="ranked">
            {#each rankedGroups as { message, count }, position (message.representative)}
              <button
                class="rank-row"
                aria-pressed={activeGroup?.message === message}
                onclick={() => inspectGroup(message)}
              >
                <span>{groupQuotes[position]}</span><strong>
                  {count} · {percent(count, groupDenominator)}%
                </strong>
                <span class="rank-track" aria-hidden="true">
                  <i style:width={`${percent(count, groupDenominator)}%`}></i>
                </span>
              </button>
              {#if activeGroup?.message === message && activeGroup}
                <div class="group-evidence panel">
                  <h3 id="group-evidence" tabindex="-1">
                    {groupRepresentative &&
                    !groupSubmissions.some((record) => record.id === groupRepresentative?.id)
                      ? 'Example from the full group'
                      : 'Representative comment'}
                  </h3>
                  {#if groupRepresentative}
                    {#if !groupSubmissions.some((record) => record.id === groupRepresentative?.id)}<p
                        class="muted small"
                      >
                        This example is not among the matching comments below.
                      </p>{/if}
                    <CommentCard record={groupRepresentative} expanded />
                  {:else}<p>The representative comment is outside this collection.</p>{/if}
                  <div class="controls evidence-actions">
                    <button
                      disabled={groupFilter === activeGroup.message.groupId}
                      onclick={() => filterGroup(activeGroup.message)}
                    >
                      Filter by this group
                    </button>
                    <button
                      class="link"
                      onclick={() => {
                        filterGroup(activeGroup.message)
                        showComments()
                      }}
                    >
                      {#if query}View comments in this group{:else}View {activeGroup.count}
                        {sampled}matching {activeGroup.count === 1 ? 'comment' : 'comments'}{/if}
                    </button>
                    <button
                      class="link"
                      onclick={() => {
                        filterGroup(activeGroup.message)
                        selectView('Timeline')
                      }}
                    >
                      View group activity
                    </button>
                  </div>
                  <Variations
                    members={groupSubmissions}
                    representative={activeGroup.message.representative}
                  />
                  <h3>Matching comments ({activeGroup.count})</h3>
                  {#each groupSubmissions.slice(groupPage * pageSize, (groupPage + 1) * pageSize) as record (record.id)}
                    <div class="group-member"><CommentCard {record} /></div>
                  {/each}
                  {#if activeGroup.count > pageSize}
                    <div class="controls pager">
                      <button disabled={!groupPage} onclick={() => groupPage--}>Previous</button><span>
                        Page {groupPage + 1}
                      </span><button
                        disabled={(groupPage + 1) * pageSize >= activeGroup.count}
                        onclick={() => groupPage++}
                      >
                        Next
                      </button>
                    </div>
                  {/if}
                </div>
              {/if}
            {/each}
          </div>
        {/if}
      </section>
    {:else if view === 'Topics'}
      <section class="view" aria-label="Topics">
        {#if stage !== 'topics'}
          <h2 id="topic-list" tabindex="-1">Topics</h2>
          <p class="empty">
            Topic assignments and map coordinates are unavailable. You can still browse and search comments.
          </p>
        {:else}
          {#if whole}
            <FullTopics
              full={whole}
              context={quoteContext}
              readable={readableByTopic}
              bind:distinct
              bind:open={
                () => (selection ? undefined : inspectedTopicId),
                (id) => {
                  inspectedTopicId = id
                  selection = undefined
                  topicPage = 0
                }
              }
              read={(id) => {
                topic(id)
                showComments()
              }}
            />
            <h3>Map of the comments you can read</h3>
            <p class="muted small">
              The map and its counts show only the {records.length.toLocaleString()} comments available here.
            </p>
          {:else}
            <div class="section-head topic-head">
              <div>
                <h2 id="topic-list" tabindex="-1">Topics in this selection</h2>
                <p class="muted">
                  Ranked by share of {`${topicTotal.toLocaleString()} ${sampled}${distinct ? 'distinct messages' : `comments with ${textLabel}`}`}.
                  {#if distinct}Comments with nearly the same wording count as one distinct message.{/if}
                  Shares compare across topics. Each message has one primary topic and may discuss several issues.
                  {#if topicFilter}The ranking compares all topics across the other active filters.{/if}
                </p>
              </div>
              <div class="count-switch" role="group" aria-label="Count by">
                <button aria-pressed={distinct} onclick={() => (distinct = true)}>Distinct messages</button>
                <button aria-pressed={!distinct} onclick={() => (distinct = false)}>
                  Comments with text
                </button>
              </div>
            </div>
            <div class="ranked">
              {#each rankedTopics as item (item.id)}
                {const typical = $derived(typicalMessages.get(item.id))}
                {const excerpt = $derived(typical && byId.get(typical.representative)?.text)}
                {const open = $derived(topicRow === item.id && activeTopic === item.id && !selection)}
                <button
                  class="rank-row"
                  aria-pressed={activeTopic === item.id}
                  aria-expanded={open}
                  disabled={!item.count}
                  onclick={(event) => void expandTopic(item.id, event.currentTarget)}
                >
                  <span>
                    <i class="swatch" style:background={item.color}></i>{item.label}
                    <small class="topic-counts">
                      {comments(item.submissions)} · {item.messages.toLocaleString()}
                      {item.messages === 1 ? 'distinct message' : 'distinct messages'}
                    </small>
                  </span><strong>{percent(item.count, topicTotal)}%</strong>
                  <span class="rank-track" aria-hidden="true">
                    <i style:width={`${percent(item.count, topicTotal)}%`} style:background={item.color}></i>
                  </span>
                </button>
                {#if excerpt && item.count && item.id !== unassigned}
                  <p class="topic-excerpt">“{quote(excerpt, quoteContext, 140)}”</p>
                {/if}
                {#if open && item.submissions}
                  <div class="topic-evidence panel">
                    <button
                      class="primary"
                      onclick={() => {
                        topic(item.id)
                        showComments()
                      }}
                    >
                      {#if query}View comments in this topic{:else}View {item.submissions}
                        {sampled}matching {item.submissions === 1 ? 'comment' : 'comments'}{/if}
                    </button>
                    {@render topicDetail(item.id, inlineExamples, false)}
                  </div>
                {/if}
              {/each}
            </div>
          {/if}
          <div class="topic-layout">
            <div class="panel topic-plot" id="topic-plot" tabindex="-1" aria-label="Text similarity map">
              {#if points.length}
                <TopicMap
                  {dataset}
                  {points}
                  representatives={byId}
                  selected={selection}
                  selectedTopic={activeTopic}
                  {inspect}
                  selectTopics={inspectTopic}
                  viewComments={viewMapComments}
                />
              {:else}
                <h3>Text similarity</h3>
                <p class="empty">No similarity coordinates are available in this selection.</p>
              {/if}
              {#if topicFilter}<p class="small muted">
                  The map compares all topics. Opening an area replaces the topic filter with the selected
                  area.
                </p>{/if}
              <div class="topic-legend" aria-label="Plotted topics">
                {#each plottedTopics as item (item.id)}
                  <button
                    class="chip"
                    aria-pressed={activeTopic === item.id}
                    onclick={() => inspectTopic(item.id)}
                  >
                    <i class="swatch" style:background={item.color}></i>{item.label} · {item.count}
                  </button>
                {/each}
              </div>
            </div>
            <aside class="panel topic-inspector" aria-label="Topic inspector">
              {#if previewTopic && !inspected && topicRow !== previewTopic.id}
                <h2 id="topic-evidence" tabindex="-1">
                  <i class="swatch" style:background={previewTopic.color}></i>{previewTopic.label}
                </h2>
                <p>
                  {previewTopic.submissions.toLocaleString()}
                  {#if whole}
                    of the comments you can read {previewTopic.submissions === 1 ? 'is' : 'are'} in this topic.
                  {:else}
                    {sampled}{previewTopic.submissions === 1 ? 'comment' : 'comments'} in this topic within the
                    current comparison.
                  {/if}
                </p>
                {const example = $derived(previewExample && byId.get(previewExample.representative))}
                {#if example?.text}
                  <h3>Representative comment</h3>
                  <blockquote>“{quote(example.text, quoteContext, 240)}”</blockquote>
                  {#if !topicBasisIds.has(example.id)}<p class="small muted">
                      Example from outside the current selection.
                    </p>{/if}
                {/if}
                <button
                  class="primary"
                  onclick={() => {
                    if (previewTopic) topic(previewTopic.id)
                    showComments()
                  }}
                >
                  {#if query}View comments in this topic{:else}View {previewTopic.submissions} matching
                    {previewTopic.submissions === 1 ? 'comment' : 'comments'}{/if}
                </button>
              {:else if inspected && selection}
                {const message = $derived(index.get(selection))}
                <h3 id="message-evidence" tabindex="-1">Inspected message</h3>
                <button
                  class="link"
                  onclick={() => {
                    selection = undefined
                    void focusHeading('topic-plot')
                  }}
                >
                  Back to map
                </button>
                {#if message && message.members.length > 1}
                  <p class="muted">
                    This one stands for {message.members.length} comments with repeated wording.
                  </p>
                  <button class="link" onclick={() => inspectGroup(message)}>
                    View repeated message group
                  </button>
                {:else}
                  <p class="muted">This point represents one comment.</p>
                {/if}
                {#if !topicBasisIds.has(inspected.id)}<p class="muted small">
                    Example from outside the current selection.
                  </p>{/if}
                <CommentCard record={inspected} expanded />
                {#if activeTopic}<button
                    disabled={topicFilter === activeTopic}
                    onclick={() => topic(activeTopic)}
                  >
                    Filter by this topic
                  </button>{/if}
              {:else}
                <h2>Explore a topic</h2>
                <p class="muted">
                  Choose a topic in the legend or ranked list to see representative wording and original
                  comments.
                </p>
                {#if !dataset.topics.length}<p>No clear topics were identified in the available text.</p>{/if}
                <button class="link" onclick={showComments}>Browse comments →</button>
              {/if}
            </aside>
          </div>
          {#if typeof dataset.provenance?.missingEmbeddings === 'number' && dataset.provenance.missingEmbeddings > 0}
            <p class="small muted">
              {dataset.provenance.missingEmbeddings} distinct messages lacked embeddings in this dataset.
            </p>
          {/if}
          {#if !whole && activeTopic && topicSummary?.submissions && !selection && topicRow !== activeTopic}
            <h3>{topicLabel(dataset, activeTopic)}</h3>
            {@render topicDetail(activeTopic, pageSize, true)}
          {/if}
        {/if}
      </section>
    {:else}
      <section class="view" aria-label="Comments">
        <h2 id="comments-heading" tabindex="-1">Original comments</h2>
        <div class="search-panel">
          <div class="controls search-controls">
            <label>
              Search mode <select
                value={mode}
                onchange={(event) => {
                  mode = event.currentTarget.value as typeof mode
                  commitQuery()
                }}
              >
                <option value="smart" disabled={!smartReady && mode !== 'smart'}>
                  Smart search
                </option>{#if ready || mode === 'fts'}<option value="fts">
                    Keyword expression (FTS5)
                  </option>{/if}<option value="exact"> Exact keyword or phrase </option>
              </select>
            </label>
            <label class="query">
              Search {includesAttachmentText ? 'comment and attachment text' : 'inline text'}
              <input
                id="comment-query"
                type="search"
                value={queryDraft}
                oninput={(event) => setQuery(event.currentTarget.value, true)}
                placeholder={smartMode && dataset.origin === 'synthetic'
                  ? 'Try bill assistance'
                  : 'Enter a keyword or phrase'}
              />
            </label>
          </div>
          {#if dataset.origin === 'snapshot' && (!snapshotSmartReady || (mode === 'fts' && !ready))}
            {#if mode === 'fts' && !ready}
              <button disabled={!!analysisBusy} onclick={() => void enableSnapshotSmartSearch('fts')}>
                Enable keyword expression search
              </button>
            {/if}
            <button disabled={!!analysisBusy} onclick={() => void enableSnapshotSmartSearch('smart')}>
              Enable Smart search
            </button>
          {/if}
          {#if dataset.origin === 'synthetic'}
            <p class="muted small">
              Smart search in this example supports these preset queries:
              {#each Object.keys(dataset.smartQueries) as item (item)}<button
                  class="link example-query"
                  onclick={() => {
                    mode = 'smart'
                    setQuery(item)
                  }}
                >
                  {item}
                </button>{/each}
            </p>
            {#if smartMode}
              <button
                class="link"
                onclick={() => {
                  mode = 'exact'
                  commitQuery()
                }}
              >
                Search all comment text
              </button>
            {/if}
          {:else if smartMode}
            <p class="muted small">
              Smart search ranks up to 100 comments using keyword and meaning matches.
            </p>
          {:else if effectiveMode === 'fts'}
            <p class="muted small">Use quoted phrases or combine terms with AND, OR, or NOT.</p>
          {:else}<p class="muted small">
              Exact search matches a literal phrase in {includesAttachmentText
                ? 'comment and attachment text'
                : 'inline text'}, ignoring case.
            </p>{/if}
          {#if canExportSearch}
            <button onclick={openExport}>
              Export {returned.length} search {returned.length === 1 ? 'match' : 'matches'}
            </button>
          {/if}
        </div>
        <div class="section-head results-head">
          <p aria-live="polite">
            {#if searchUnavailable}
              {analysisBusy
                ? 'Preparing the selected search mode…'
                : 'Enable the selected search mode or choose another mode to see results.'}
            {:else if searchBusy}<LoadingIndicator />Searching…
            {:else if searchIssue}{searchIssue}
            {:else if !unsupportedQuery}
              <strong>{returned.length}</strong>
              {query.trim() && smartMode
                ? dataset.origin === 'synthetic'
                  ? `ranked example ${returned.length === 1 ? 'comment' : 'comments'}`
                  : `ranked ${sampled}${returned.length === 1 ? 'comment' : 'comments'}`
                : `matching ${sampled}${returned.length === 1 ? 'comment' : 'comments'}`}{collapse &&
              entryCount !== returned.length
                ? ` · ${entryCount} ${entryCount === 1 ? 'result' : 'results'} with similar wording grouped`
                : ''}
            {:else}Smart search in this preview supports only the examples above.{/if}
          </p>
          <div class="controls results-actions">
            <label class="sort">
              Sort <select bind:value={sort} onchange={() => (page = 0)}>
                <option value="relevance">
                  {query.trim() && smartMode
                    ? 'Smart ranking'
                    : query.trim() && effectiveMode === 'fts'
                      ? 'Keyword ranking'
                      : 'Original order'}
                </option><option value="newest">Newest posted</option><option value="oldest">
                  Oldest posted
                </option>
              </select>
            </label>
            <label class="check">
              <input type="checkbox" bind:checked={collapse} onchange={() => (page = 0)} /> Group similar comments
            </label>
            <button disabled={!matched.some((record) => record.text)} onclick={surprise}>Surprise me</button>
          </div>
        </div>
        {#if surpriseRecord}
          <section class="panel surprise" aria-label="Random comment">
            <h3>A random comment</h3>
            {#key surpriseRecord.id}<CommentCard record={surpriseRecord} expanded />{/key}
            <button class="link" onclick={() => (surpriseId = undefined)}>Close random comment</button>
          </section>
        {/if}
        {#if !entryCount && !unsupportedQuery && !searchUnavailable && !searchBusy && !searchIssue}<p
            class="empty"
          >
            No comments match this search and selection.
            {#if query}<button class="link" onclick={() => setQuery('')}>Clear search</button>{/if}
            {#if filters.length}<button class="link" onclick={() => clear()}>Remove filters</button>{/if}
          </p>{/if}
        {#each visibleEntries as members (members[0].id)}
          <CommentCard
            record={members[0]}
            query={query.trim()}
            evidence={hitEvidence.get(members[0].id)}
            highlightQuery={exactQuery}
          />
          {#if members.length > 1}
            <details
              class="similar"
              open={expandedResult === members[0].id}
              ontoggle={(event) => {
                if (event.currentTarget.open && expandedResult !== members[0].id) {
                  expandedResult = members[0].id
                  expandedResultPage = 0
                } else if (!event.currentTarget.open && expandedResult === members[0].id) expandedResult = ''
              }}
            >
              <summary>
                {members.length - 1} more matching {members.length === 2 ? 'comment' : 'comments'}
              </summary>
              {#if expandedResult === members[0].id}
                {const remainingPages = $derived(Math.ceil((members.length - 1) / pageSize))}
                {const resultPage = $derived(Math.min(expandedResultPage, remainingPages - 1))}
                {#each members.slice(1 + resultPage * pageSize, 1 + (resultPage + 1) * pageSize) as record (record.id)}
                  <CommentCard
                    {record}
                    query={query.trim()}
                    evidence={hitEvidence.get(record.id)}
                    highlightQuery={exactQuery}
                  />
                {/each}
                {#if remainingPages > 1}
                  <div class="controls pager">
                    <button disabled={!resultPage} onclick={() => (expandedResultPage = resultPage - 1)}>
                      Previous
                    </button>
                    <span>Page {resultPage + 1} of {remainingPages}</span>
                    <button
                      disabled={resultPage + 1 >= remainingPages}
                      onclick={() => (expandedResultPage = resultPage + 1)}
                    >
                      Next
                    </button>
                  </div>
                {/if}
              {/if}
            </details>
          {/if}
        {/each}
        {#if lastPage}
          <div class="controls pager">
            <button disabled={!currentPage} onclick={() => (page = currentPage - 1)}>Previous</button>
            <span>Page {currentPage + 1} of {lastPage + 1}</span><button
              disabled={currentPage === lastPage}
              onclick={() => (page = currentPage + 1)}
            >
              Next
            </button>
          </div>
        {/if}
      </section>
    {/if}
  {/if}
</main>
{#snippet findingAction(finding: Finding)}
  {#if finding.words}
    <ul class="standout-words" aria-label={finding.text}>
      {#each finding.words as { term, query: word, share: used } (term)}
        <li>
          <button title={`Read comments that mention “${word}”`} onclick={() => openWord(word)}>
            <span>{term}</span>
            {used}%
          </button>
        </li>
      {/each}
    </ul>
  {:else}
    <button class="link finding-action" onclick={() => openFinding(finding)}>
      {finding.action} →
    </button>
  {/if}
  {#if finding.method}
    <details>
      <summary>How this was calculated</summary>
      <p class="small muted">{finding.method}</p>
    </details>
  {/if}
{/snippet}

{#snippet topicDetail(id: string, size: number, expanded: boolean)}
  <!-- A restored page number can exceed the pages at this size. -->
  {const last = $derived(Math.max(0, Math.ceil(topicExamples.length / size) - 1))}
  {const current = $derived(Math.min(topicPage, last))}
  <div class="controls evidence-actions">
    <button disabled={topicFilter === id} onclick={() => topic(id)}> Filter by this topic </button>
    <button
      class="link"
      onclick={() => {
        topic(id)
        selectView('Timeline')
      }}
    >
      View topic activity
    </button>
  </div>
  <h3>Representative comments</h3>
  {#each topicExamples.slice(current * size, (current + 1) * size) as record (record.id)}
    {#if !topicBasisIds.has(record.id)}<p class="muted small">
        Example from outside the current selection.
      </p>{/if}
    <CommentCard {record} {expanded} />
  {/each}
  {#if last}
    <div class="controls pager">
      <button disabled={!current} onclick={() => (topicPage = current - 1)}>Previous</button><span>
        Page {current + 1}
      </span><button disabled={current >= last} onclick={() => (topicPage = current + 1)}> Next </button>
    </div>
  {/if}
{/snippet}

<footer>
  Public Comment Explorer <span>·</span>
  <a href="https://www.regulations.gov/">Official records on Regulations.gov</a>
</footer>
