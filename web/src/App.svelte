<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import { SvelteMap } from 'svelte/reactivity'
  import { adapter } from './adapter'
  import type { Collection, Dataset, Message, Source, Stage } from './contracts'
  import { download } from './files'
  import {
    clip,
    countUnits,
    groupResults,
    indexMessages,
    matches,
    percent,
    search,
    topicLabel,
    unassigned,
  } from './selectors'
  import type { Category, Filter } from './selectors'
  import CommentCard from './Record.svelte'
  import Timeline from './Timeline.svelte'
  import TopicMap from './TopicMap.svelte'

  const views = ['Overview', 'Repeated messages', 'Topics', 'Comments'] as const
  const keyName = 'public-comment-explorer.preview-key'
  const pageSize = 10
  const stages: Record<Stage, string> = {
    loaded: 'Data loaded',
    browsing: 'Browsing and keyword search ready',
    groups: 'Repeated-text groups ready',
    smart: 'Smart search examples ready',
    topics: 'Topics and map ready',
  }
  let dataset = $state.raw<Dataset>()
  let view = $state<(typeof views)[number]>('Overview')
  let stage = $state<Stage>()
  let filters = $state<Filter[]>([])
  let selection = $state<string>()
  let inspectedGroupId = $state<string>()
  let inspectedTopicId = $state<string>()
  let stickyHeight = $state(0)
  let distinct = $state(true)
  let query = $state('')
  let queryDraft = $state('')
  let queryTimer: ReturnType<typeof setTimeout> | undefined
  let mode = $state<'smart' | 'exact'>('exact')
  let sort = $state('relevance')
  let collapse = $state(true)
  let page = $state(0)
  let input = $state('')
  let source = $state<Source>()
  let scope = $state<Collection['scope']>('docket')
  let limit = $state<number | undefined>(40)
  let since = $state('')
  let scenario = $state<Collection['scenario']>('normal')
  let needsConfirm = $state(false)
  let entryError = $state('')
  let controller: AbortController | undefined
  let busy = $state(false)
  let collected = $state(0)
  let expected = $state(0)
  let request = $state<Collection>()
  let issue = $state('')
  let fileInput: HTMLInputElement
  let importWorker = $state.raw<Worker>()
  let keyOpen = $state(false)
  let keyDraft = $state('')
  let remember = $state(false)
  let connection = $state(false)
  let checking = $state(false)
  let keyIssue = $state('')
  let keyGeneration = 0
  try {
    const remembered = !!localStorage.getItem(keyName)
    connection = remembered
    remember = remembered
  } catch {
    keyIssue = 'Local storage is unavailable. You can connect for this session.'
  }

  let records = $derived(dataset?.records ?? [])
  let index = $derived(indexMessages(dataset?.messages ?? []))
  let byId = $derived(new Map(records.map((record) => [record.id, record])))
  let matched = $derived(records.filter((record) => matches(record, filters, index)))
  let inline = $derived(matched.filter((record) => record.text).length)
  let repeats = $derived(matched.filter((record) => record.text && index.get(record.id)?.groupId).length)
  let attachmentTotal = $derived(matched.reduce((sum, record) => sum + (record.attachmentCount ?? 0), 0))
  let grouped = $derived(stage === 'groups' || stage === 'smart' || stage === 'topics')
  let smartReady = $derived(stage === 'smart' || stage === 'topics')
  let smartMode = $derived(smartReady && mode === 'smart')
  let unsupportedQuery = $derived(
    smartMode &&
      !!query.trim() &&
      !Object.hasOwn(dataset?.smartQueries ?? {}, query.trim().toLocaleLowerCase()),
  )
  let returned = $derived(dataset ? search(dataset, matched, smartMode ? 'smart' : 'exact', query) : [])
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
  let largestGroup = $derived(
    allGroups
      .map((message) => ({ message, count: selectionGroupCounts.get(message.groupId!) ?? 0 }))
      .filter((group) => group.count)
      .sort((a, b) => b.count - a.count)[0],
  )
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
  let rankedTopics = $derived(
    [...(dataset?.topics ?? []), { id: unassigned, keywords: ['No clear topic'], color: '#788781' }]
      .map((topic) => {
        const submissions = topicBasis.filter(
          (record) => record.text && (index.get(record.id)?.topic ?? unassigned) === topic.id,
        )
        return {
          ...topic,
          submissions: submissions.length,
          count: distinct ? countUnits(submissions, index, true) : submissions.length,
        }
      })
      .sort((a, b) => b.count - a.count),
  )
  let topicSummary = $derived(rankedTopics.find((topic) => topic.id === activeTopic))
  let topicPoints = $derived(
    (dataset?.messages ?? []).filter((message) => message.members.some((id) => topicBasisIds.has(id))),
  )
  let points = $derived(topicPoints.filter((message) => message.point))
  let inspected = $derived(
    selection
      ? (byId.get(selection) ??
          topicBasis.find((record) => index.get(record.id)?.representative === selection))
      : undefined,
  )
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
      .flatMap(
        (message) =>
          byId.get(message.representative) ??
          topicBasis.find((record) => message.members.includes(record.id)) ??
          [],
      ),
  )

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
    choose('group', message.groupId!, `Group · ${clip(excerpt, 40)}`)
  }

  function inspectTopic(id: string) {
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
    clearTimeout(queryTimer)
    cancelImport()
  })

  function showComments() {
    setQuery('')
    sort = 'relevance'
    collapse = false
    page = 0
    view = 'Comments'
    void focusHeading('comments-heading')
  }

  function apply(filter: Filter) {
    filters = [...filters.filter((current) => current.category !== filter.category), filter]
    page = 0
    groupPage = 0
    topicPage = 0
  }

  function clear(category?: Category) {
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
    inspectedTopicId = message.topic ?? unassigned
    selection = message.representative
    topicPage = 0
    void focusHeading('message-evidence')
  }

  function reset() {
    cancelImport()
    clear()
    setQuery('')
    mode = 'exact'
    sort = 'relevance'
    collapse = true
    distinct = true
    view = 'Overview'
  }

  function openExample() {
    stop()
    request = undefined
    issue = ''
    reset()
    mode = 'smart'
    dataset = adapter.example()
    stage = 'topics'
  }

  function home() {
    stop()
    dataset = undefined
    request = undefined
    issue = ''
    stage = undefined
    reset()
  }

  function resolve() {
    entryError = ''
    needsConfirm = false
    try {
      source = adapter.resolve(input)
      scope = 'docket'
    } catch (error) {
      source = undefined
      entryError = error instanceof Error ? error.message : 'Unable to parse this record.'
    }
  }

  function stop() {
    if (controller) {
      controller.abort()
      controller = undefined
      busy = false
      issue = 'Preview paused.'
    }
  }

  async function collect(resume = false) {
    if (!resume) {
      if (!source || typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1 || limit > 100000)
        return
      if (limit > 500 && !needsConfirm) {
        needsConfirm = true
        return
      }
      request = { source, scope, limit, since, scenario }
      reset()
      dataset = undefined
      stage = undefined
      collected = 0
      expected = 0
      needsConfirm = false
    }
    if (!request) return
    const run = new AbortController()
    controller = run
    issue = ''
    busy = true
    try {
      await adapter.collect(
        resume ? { ...request, scenario: 'normal' } : request,
        run.signal,
        (event) => {
          if (controller !== run) return
          if (event.type === 'stage') {
            dataset = event.dataset
            stage = event.stage
          } else if (event.type === 'progress') {
            collected = event.collected
            expected = event.expected
          } else {
            issue = event.reason
            if (event.dataset) dataset = event.dataset
          }
        },
        resume ? collected : 0,
      )
    } catch (error) {
      if (!run.signal.aborted && controller === run)
        issue = error instanceof Error ? error.message : 'Preview failed.'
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
    if (!file) return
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
        stop()
        issue = ''
        request = undefined
        reset()
        dataset = data.dataset
        stage = 'browsing'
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
    if (!(await adapter.validateKey(candidate))) {
      if (generation !== keyGeneration) return
      checking = false
      keyIssue =
        'That value did not pass the preview format check. Enter 8–128 letters, numbers, hyphens, or underscores.'
      return
    }
    if (generation !== keyGeneration) return
    checking = false
    keyDraft = ''
    connection = true
    try {
      // Phase 2 stores only a simulated connection marker and has no use for the credential.
      if (remember) localStorage.setItem(keyName, 'connected')
      else localStorage.removeItem(keyName)
    } catch {
      keyIssue = 'Local storage is unavailable. Connected for this session.'
    }
  }

  function disconnect() {
    keyGeneration++
    checking = false
    connection = false
    keyDraft = ''
    keyIssue = ''
    try {
      localStorage.removeItem(keyName)
    } catch {
      keyIssue = 'Local storage is unavailable. Disconnected for this session.'
    }
  }

  function choose(category: Category, value: string, label = value) {
    if (value) {
      if (category === 'group') inspectedGroupId = value
      apply({ category, value, label })
    } else clear(category)
  }
</script>

<a class="skip" href="#main">Skip to content</a>
<header class="site-header">
  <div class="header-inner">
    <button class="brand" onclick={home}>Public Comment Explorer</button>
    <div class="controls header-controls">
      <button onclick={() => fileInput.click()}>Import CSV / JSON</button>
      <button aria-expanded={keyOpen} onclick={() => (keyOpen = !keyOpen)}>
        <span class={['status-dot', { connected: connection }]}></span>{connection
          ? 'Preview connected'
          : 'Demo mode'}
      </button>
    </div>
  </div>
</header>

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
      <h2>API connection</h2>
      <p>
        Register for a free key, verify your email, then retrieve the key in the GSA email. You can use a
        sample value here: validation and connection are simulated.
      </p>
      <p><a href="https://open.gsa.gov/api/regulationsgov/">Get a key from GSA</a></p>
      <form
        class="controls"
        onsubmit={(event) => {
          event.preventDefault()
          void validate()
        }}
      >
        <label>API key <input type="password" bind:value={keyDraft} autocomplete="off" required /></label>
        <label class="check">
          <input type="checkbox" bind:checked={remember} /> Remember preview connection on this device
        </label>
        <button disabled={checking} class="primary">
          {checking ? 'Checking…' : connection ? 'Change key' : 'Validate key'}
        </button>
        {#if connection}<button type="button" onclick={disconnect}>Disconnect</button>{/if}
      </form>
      {#if keyIssue}<p role="alert" class="notice">{keyIssue}</p>{/if}
    </section>
  {/if}
  {#if importWorker}<p role="status" class="notice">Importing comments…</p>{/if}
  {#if entryError}<p role="alert" class="notice">{entryError}</p>{/if}

  {#if !dataset}
    <section class="hero">
      <h1>Explore public comments</h1>
      <p>
        See when comments were posted, find repeated messages, and follow themes back to individual
        submissions.
      </p>
    </section>
    <div class="entry-grid">
      <section class="entry">
        <h2>Explore a regulation</h2>
        <p class="muted">
          Collection is simulated in this preview. Official records are available on Regulations.gov.
        </p>
        <form
          onsubmit={(event) => {
            event.preventDefault()
            resolve()
          }}
        >
          <label>
            Docket ID, document ID, or Regulations.gov URL
            <input
              bind:value={input}
              placeholder="EPA-HQ-OAR-2024-0001"
              oninput={() => {
                source = undefined
                needsConfirm = false
              }}
              required
            />
          </label>
          <button type="submit" class="primary">Resolve record</button>
        </form>
        {#if source}
          <div class="resolved">
            <h3>{source.title}</h3>
            <p><a href={source.url}>Open official {source.kind}</a> · Title lookup is simulated.</p>
            <form
              onsubmit={(event) => {
                event.preventDefault()
                void collect()
              }}
            >
              <div class="controls">
                <label>
                  Collection scope <select bind:value={scope} onchange={() => (needsConfirm = false)}>
                    <option value="docket">Whole docket</option>{#if source.kind === 'document'}<option
                        value="document"
                      >
                        This document
                      </option>{/if}
                  </select>
                </label>
                <label>
                  Record limit <input
                    type="number"
                    min="1"
                    max="100000"
                    bind:value={limit}
                    oninput={() => (needsConfirm = false)}
                    required
                  />
                </label>
                <label>
                  Posted on or after <input
                    type="date"
                    bind:value={since}
                    oninput={() => (needsConfirm = false)}
                  />
                </label>
                <label>
                  Preview behavior <select bind:value={scenario} onchange={() => (needsConfirm = false)}>
                    <option value="normal">Normal</option><option value="offline">Offline</option><option
                      value="rate-limit"
                    >
                      Rate limit
                    </option><option value="model-unavailable">Model unavailable</option>
                  </select>
                </label>
              </div>
              <p class="muted small">
                Live demo keys are for small collections. Larger live collections will require a personal key.
              </p>
              {#if needsConfirm && typeof limit === 'number'}<p class="notice">
                  A collection of {limit.toLocaleString()} records may take time and use substantial API quota when
                  live. This preview supplies up to 40 synthetic records.
                </p>{/if}
              <button class="primary" disabled={busy}>
                {needsConfirm ? 'Confirm preview collection' : 'Start preview collection'}
              </button>
            </form>
          </div>
        {/if}
      </section>
      <section class="entry sample">
        <span class="tag">Synthetic example</span>
        <h2>Drinking water rate notices</h2>
        <p>
          Explore 40 fictional submissions about rate increases, language access, and reporting for small
          utilities.
        </p>
        <button class="primary" onclick={openExample}>Open example</button>
        <p class="small muted">Snapshot dated April 30, 2025 · Two fictional documents · No API key needed</p>
      </section>
      <section class="entry import">
        <h2>Import your data</h2>
        <p>
          Open a comment CSV or JSON file from your device. Browse inline text, posting dates, and available
          metadata.
        </p>
        <button onclick={() => fileInput.click()}>Choose a file</button>
        <p class="small muted">Files stay in this browser session.</p>
      </section>
    </div>
  {/if}

  {#if busy || issue}
    <section class="progress" aria-label="Collection progress">
      {#if busy}
        <p role="status">
          {expected
            ? `${collected} of ${expected} synthetic records collected`
            : 'Preparing preview collection'}{stage ? ` · ${stages[stage]}` : ''}
        </p>
        {#if expected}<progress max={expected} value={collected} aria-label="Records collected"
          ></progress>{/if}
        <button onclick={stop}>Pause collection</button>
      {:else}
        <p role="status">{dataset?.partial ? `${collected} collected so far · ` : ''}{issue}</p>
        <div class="controls">
          {#if request}<button onclick={() => void collect(true)}>
              {collected ? 'Resume collection' : 'Retry preview'}
            </button>{/if}
          {#if dataset}<button class="link" onclick={showComments}>Search collected comments</button>{/if}
        </div>
      {/if}
    </section>
  {/if}

  {#if dataset}
    <section class="dataset-head">
      <div class="dataset-copy">
        <span class="tag">
          {dataset.origin === 'synthetic' ? 'Synthetic preview' : 'Local import'}{dataset.partial
            ? ' · Partial collection'
            : ''}
        </span>
        <h1>{dataset.title}</h1>
        {#if dataset.origin === 'import'}
          <p class="small muted">{dataset.description}</p>
        {:else}
          <details class="dataset-details">
            <summary>About this dataset{dataset.snapshot ? ` · ${dataset.snapshot}` : ''}</summary>
            <p class="small muted">{dataset.description}</p>
          </details>
        {/if}
        {#if dataset.source}<a href={dataset.source}>Requested official record</a>{/if}
      </div>
      <details class="download">
        <summary>Download comments</summary>
        <div class="download-options">
          <p>Current selection · {matched.length} {dataset.partial ? 'partial ' : ''}records</p>
          <div class="controls">
            <button onclick={() => download(matched, 'csv', 'selection', dataset?.partial)}>CSV</button>
            <button onclick={() => download(matched, 'json', 'selection', dataset?.partial)}>JSON</button>
          </div>
          {#if filters.length}
            <p>All loaded · {records.length} {dataset.partial ? 'partial ' : ''}records</p>
            <div class="controls">
              <button onclick={() => download(records, 'csv', 'all', dataset?.partial)}>CSV</button>
              <button onclick={() => download(records, 'json', 'all', dataset?.partial)}>JSON</button>
            </div>
          {/if}
        </div>
      </details>
    </section>

    <div class="view-switch" bind:offsetHeight={stickyHeight}>
      <nav aria-label="Analysis views">
        {#each views as name (name)}
          <button aria-current={view === name ? 'page' : undefined} onclick={() => (view = name)}>
            {name}
          </button>
        {/each}
      </nav>
      <div class="filters" aria-label="Active filters">
        <strong aria-live="polite">{matched.length} of {records.length} loaded records</strong>
        {#each filters as filter (filter.category)}
          <button
            class="chip"
            aria-label={`Remove ${filter.category} filter: ${filter.label}`}
            onclick={() => clear(filter.category)}
          >
            {filter.label} <span aria-hidden="true">×</span>
          </button>
        {/each}
        {#if filters.length}<button class="link" onclick={() => clear()}>Clear all</button>{/if}
      </div>
    </div>

    {#if view === 'Overview'}
      <section aria-label="Overview" class="view">
        {#if grouped && inline}
          <h2>
            {repeats} of {inline}
            {filters.length ? 'selected ' : ''}comments with text share repeated wording
          </h2>
          <div class="proportion" aria-hidden="true">
            <span style:width={`${percent(repeats, inline)}%`}></span>
          </div>
          <p class="muted small">
            {percent(repeats, inline)}% are in repeated-text groups · {inline - repeats} are outside those groups.
          </p>
          {#if largestGroup}
            {const excerpt = $derived(
              byId.get(largestGroup.message.representative)?.text ??
                matched.find((record) => index.get(record.id)?.groupId === largestGroup?.message.groupId)
                  ?.text,
            )}
            <div class="finding">
              <h3>Most repeated message</h3>
              {#if excerpt}<blockquote>“{clip(excerpt, 170)}”</blockquote>{/if}
              <button class="primary" onclick={() => inspectGroup(largestGroup.message)}>
                View {largestGroup.count}
                {largestGroup.count === 1 ? 'submission' : 'submissions'}
              </button>
            </div>
          {/if}
        {:else}
          <h2>At a glance</h2>
          <p>
            {inline
              ? `${inline} comments have inline text. Repeated-text groups are unavailable.`
              : 'There is no inline text in this selection.'}
          </p>
        {/if}
        <p class="muted small">
          {matched.length - inline} without inline text · {attachmentTotal} known attachments. Attachment contents
          are outside this analysis.
        </p>
        <button class="link" onclick={showComments}>Browse original comments</button>
        <Timeline records={timelineBasis} {dataset} {index} {apply} {grouped} selectedDate={dateFilter} />
      </section>
    {:else if view === 'Repeated messages'}
      <section class="view" aria-label="Repeated messages">
        <h2>Repeated messages</h2>
        <p class="muted">
          Shares use {groupDenominator} submissions with inline text across groups. Date and other filters still
          apply.
        </p>
        {#if !grouped}<p class="empty">
            Repeated-text groups are unavailable. You can browse the original records in Comments.
          </p>
        {:else if !rankedGroups.length}<p class="empty">No repeated-text groups in this selection.</p>{/if}
        <div class="ranked">
          {#each rankedGroups as { message, count } (message.representative)}
            {const excerpt = $derived(
              byId.get(message.representative)?.text ??
                matched.find((record) => message.members.includes(record.id))?.text ??
                message.representative,
            )}
            <button
              class="rank-row"
              aria-pressed={activeGroup?.message === message}
              onclick={() => inspectGroup(message)}
            >
              <span>“{clip(excerpt)}”</span><strong>{count} · {percent(count, groupDenominator)}%</strong>
              <span class="rank-track" aria-hidden="true">
                <i style:width={`${percent(count, groupDenominator)}%`}></i>
              </span>
            </button>
          {/each}
        </div>
        {#if activeGroup}
          <h3 id="group-evidence" tabindex="-1">
            {groupRepresentative && !groupSubmissions.some((record) => record.id === groupRepresentative?.id)
              ? 'Example from the full group'
              : 'Representative comment'}
          </h3>
          {#if groupRepresentative}
            {#if !groupSubmissions.some((record) => record.id === groupRepresentative?.id)}<p
                class="muted small"
              >
                This comment falls outside the matching submissions below.
              </p>{/if}
            <CommentCard record={groupRepresentative} expanded />
          {:else}<p>Representative record is outside this collection.</p>{/if}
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
              View {activeGroup.count} matching comments
            </button>
            <button
              class="link"
              onclick={() => {
                filterGroup(activeGroup.message)
                view = 'Overview'
                void focusHeading('activity-heading')
              }}
            >
              View group activity
            </button>
          </div>
          <h3>Matching submissions ({activeGroup.count})</h3>
          {#each groupSubmissions.slice(groupPage * pageSize, (groupPage + 1) * pageSize) as record (record.id)}
            <CommentCard {record} />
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
        {/if}
      </section>
    {:else if view === 'Topics'}
      <section class="view" aria-label="Topics">
        {#if !dataset.topics.length}
          <h2>Topics</h2>
          <p class="empty">
            Topic assignments and map coordinates are unavailable. You can still browse and search comments.
          </p>
        {:else}
          <TopicMap
            {dataset}
            {points}
            representatives={byId}
            selected={selection}
            selectedTopic={activeTopic}
            {inspect}
            selectTopics={inspectTopic}
          />
          {#if inspected && selection}
            <h3 id="message-evidence" tabindex="-1">Inspected message</h3>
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
          {/if}
          <div class="section-head topic-head">
            <div>
              <h2 id="topic-list" tabindex="-1">Topics in this selection</h2>
              <p class="muted">
                Ranked by share of {topicTotal}
                {distinct ? 'distinct messages' : 'submissions with inline text'}. Shares compare across
                topics. Each message has one primary topic and may discuss several issues.
              </p>
            </div>
            <label>
              Count by <select bind:value={distinct}>
                <option value={true}>Distinct messages</option><option value={false}>All submissions</option>
              </select>
            </label>
          </div>
          <div class="ranked">
            {#each rankedTopics as item (item.id)}
              <button
                class="rank-row"
                aria-pressed={activeTopic === item.id}
                disabled={!item.count}
                onclick={() => inspectTopic(item.id)}
              >
                <span>
                  <i class="swatch" style:background={item.color}></i>{item.keywords.join(' · ')}
                </span><strong>{item.count} · {percent(item.count, topicTotal)}%</strong>
                <span class="rank-track" aria-hidden="true">
                  <i style:width={`${percent(item.count, topicTotal)}%`} style:background={item.color}></i>
                </span>
              </button>
            {/each}
          </div>
          {#if activeTopic && topicSummary?.submissions}
            <h3 id="topic-evidence" tabindex="-1">{topicLabel(dataset, activeTopic)}</h3>
            <div class="controls evidence-actions">
              {#if !selection}<button
                  disabled={topicFilter === activeTopic}
                  onclick={() => topic(activeTopic)}
                >
                  Filter by this topic
                </button>{/if}
              <button
                class="link"
                onclick={() => {
                  topic(activeTopic)
                  showComments()
                }}
              >
                View {topicSummary.submissions} matching comments
              </button>
              <button
                class="link"
                onclick={() => {
                  topic(activeTopic)
                  view = 'Overview'
                  void focusHeading('activity-heading')
                }}
              >
                View topic activity
              </button>
            </div>
            <h3>Representative comments</h3>
            {#each topicExamples.slice(topicPage * pageSize, (topicPage + 1) * pageSize) as record (record.id)}
              {#if !topicBasisIds.has(record.id)}<p class="muted small">
                  Example from outside the current selection.
                </p>{/if}
              <CommentCard {record} expanded />
            {/each}
            {#if topicExamples.length > pageSize}
              <div class="controls pager">
                <button disabled={!topicPage} onclick={() => topicPage--}>Previous</button><span>
                  Page {topicPage + 1}
                </span><button
                  disabled={(topicPage + 1) * pageSize >= topicExamples.length}
                  onclick={() => topicPage++}
                >
                  Next
                </button>
              </div>
            {/if}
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
                value={smartReady ? mode : 'exact'}
                onchange={(event) => {
                  mode = event.currentTarget.value as typeof mode
                  commitQuery()
                }}
              >
                <option value="smart" disabled={!smartReady}>Smart search</option><option value="exact">
                  Exact keyword or phrase
                </option>
              </select>
            </label>
            <label class="query">
              Search inline text <input
                type="search"
                value={queryDraft}
                oninput={(event) => setQuery(event.currentTarget.value, true)}
                placeholder={smartReady && mode === 'smart'
                  ? 'Try bill assistance'
                  : 'Enter a keyword or phrase'}
              />
            </label>
          </div>
          {#if smartReady && mode === 'smart'}
            <p class="muted small">
              Try a Smart search example:
              {#each Object.keys(dataset.smartQueries) as item (item)}<button
                  class="link example-query"
                  onclick={() => {
                    setQuery(item)
                  }}
                >
                  {item}
                </button>{/each}
            </p>
            <button
              class="link"
              onclick={() => {
                mode = 'exact'
                commitQuery()
              }}
            >
              Search all comment text
            </button>
          {:else}<p class="muted small">
              Exact search matches a literal phrase in inline text, ignoring case.
            </p>{/if}
          <details class="filter-options">
            <summary>Filter comments</summary>
            <p class="muted small">
              Filters intersect. Choosing another value in the same category replaces it.
            </p>
            <div class="controls">
              <label>
                Posted date <input
                  type="date"
                  value={postedDay}
                  onchange={(event) => {
                    const day = event.currentTarget.value
                    choose('date', day ? `posted/${day}/${day}` : '', `Posted ${day}`)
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
                      {clip(byId.get(message.representative)?.text ?? message.representative, 65)}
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
          </details>
        </div>
        <div class="section-head results-head">
          <p aria-live="polite">
            {#if !unsupportedQuery}
              <strong>{returned.length}</strong>
              {query.trim() && smartMode ? 'ranked example submissions' : 'matching submissions'}{collapse &&
              entryCount !== returned.length
                ? ` shown in ${entryCount} results`
                : ''}
            {:else}Smart search in this preview supports only the examples above.{/if}
          </p>
          <div class="controls">
            <label>
              Sort <select bind:value={sort} onchange={() => (page = 0)}>
                <option value="relevance">
                  {query.trim() && smartReady && mode === 'smart' ? 'Smart ranking' : 'Original order'}
                </option><option value="newest">Newest posted</option><option value="oldest">
                  Oldest posted
                </option>
              </select>
            </label>
            <label class="check">
              <input type="checkbox" bind:checked={collapse} onchange={() => (page = 0)} /> Group similar submissions
            </label>
          </div>
        </div>
        {#if queryDraft === query && query.trim() && returned.length}
          <details class="download result-download">
            <summary>
              Download {returned.length} search {returned.length === 1 ? 'result' : 'results'}{dataset.partial
                ? ' · Partial collection'
                : ''}
            </summary>
            <div class="download-options controls">
              <button onclick={() => download(sorted, 'csv', 'search', dataset?.partial)}>CSV</button>
              <button onclick={() => download(sorted, 'json', 'search', dataset?.partial)}>JSON</button>
            </div>
          </details>
        {/if}
        {#if !entryCount && !unsupportedQuery}<p class="empty">
            No comments match this search and selection.
          </p>{/if}
        {#each visibleEntries as members (members[0].id)}
          <CommentCard record={members[0]} query={query.trim()} />
          {#if members.length > 1}
            <details class="similar">
              <summary>
                {members.length - 1} more matching {members.length === 2 ? 'submission' : 'submissions'}
              </summary>
              {#each members.slice(1) as record (record.id)}<CommentCard
                  {record}
                  query={query.trim()}
                />{/each}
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
<footer>
  Public Comment Explorer <span>·</span>
  <a href="https://www.regulations.gov/">Official records on Regulations.gov</a>
</footer>
