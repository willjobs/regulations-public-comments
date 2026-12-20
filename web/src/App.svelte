<script lang="ts">
  import { adapter } from './adapter'
  import type { Collection, Dataset, Message, Source, Stage } from './contracts'
  import { download, parseImport } from './files'
  import { clip, countUnits, indexMessages, matches, percent, search, topicLabel, unassigned } from './selectors'
  import type { Category, Filter } from './selectors'
  import CommentCard from './Record.svelte'
  import Timeline from './Timeline.svelte'
  import TopicMap from './TopicMap.svelte'

  const views = ['Overview', 'Form Letters', 'Topics', 'Comments'] as const
  const keyName = 'public-comment-explorer.preview-key'
  const pageSize = 10
  const stages: Record<Stage, string> = {
    loaded: 'Data loaded', browsing: 'Browsing and keyword search ready',
    groups: 'Repeated-text groups ready', smart: 'Smart search examples ready', topics: 'Topics and map ready',
  }
  let dataset = $state<Dataset>()
  let view = $state<(typeof views)[number]>('Overview')
  let stage = $state<Stage>()
  let filters = $state<Filter[]>([])
  let selection = $state<string>()
  let distinct = $state(true)
  let query = $state('')
  let mode = $state<'smart' | 'exact'>('smart')
  let sort = $state('relevance')
  let collapse = $state(true)
  let page = $state(0)
  let exportScope = $state<'filtered' | 'all'>('filtered')
  let input = $state('')
  let source = $state<Source>()
  let scope = $state<Collection['scope']>('docket')
  let limit = $state(40)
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
  let byId = $derived(new Map(records.map(record => [record.id, record])))
  let matched = $derived(records.filter(record => matches(record, filters, index)))
  let inline = $derived(matched.filter(record => record.text).length)
  let repeats = $derived(matched.filter(record => record.text && index.get(record.id)?.groupId).length)
  let attachmentTotal = $derived(matched.reduce((sum, record) => sum + (record.attachmentCount ?? 0), 0))
  let grouped = $derived(stage === 'groups' || stage === 'smart' || stage === 'topics')
  let smartReady = $derived(stage === 'smart' || stage === 'topics')
  let returned = $derived(dataset ? search(dataset, matched, smartReady ? mode : 'exact', query) : [])
  let sorted = $derived(sort === 'relevance' ? returned : [...returned].sort((a, b) => {
    if (!a.posted || !b.posted) return Number(!!b.posted) - Number(!!a.posted)
    return sort === 'newest' ? b.posted.localeCompare(a.posted) : a.posted.localeCompare(b.posted)
  }))
  let entries = $derived.by(() => {
    const groupedResults = new Map<string, typeof sorted>()
    for (const record of sorted) {
      const id = collapse ? index.get(record.id)?.representative ?? record.id : record.id
      const members = groupedResults.get(id) ?? []
      members.push(record)
      groupedResults.set(id, members)
    }
    return [...groupedResults.values()]
  })
  let lastPage = $derived(Math.max(0, Math.ceil(entries.length / pageSize) - 1))
  let currentPage = $derived(Math.min(lastPage, page))
  let matchingIds = $derived(new Set(matched.map(record => record.id)))
  let rankedGroups = $derived((dataset?.messages ?? []).filter(message => message.groupId)
    .map(message => ({ message, count: message.members.filter(id => matchingIds.has(id)).length }))
    .filter(group => group.count).sort((a, b) => b.count - a.count))
  let activeGroup = $derived(rankedGroups.find(group => group.message.groupId === filters.find(filter => filter.category === 'group')?.value))
  let activeTopic = $derived(filters.find(filter => filter.category === 'topic')?.value)
  let topicTotal = $derived(countUnits(matched, index, distinct))
  let rankedTopics = $derived([
    ...(dataset?.topics ?? []),
    { id: unassigned, keywords: ['No clear topic'], color: '#788781' },
  ].map(topic => ({
    ...topic, count: countUnits(matched.filter(record => (index.get(record.id)?.topic ?? unassigned) === topic.id), index, distinct),
  })).sort((a, b) => b.count - a.count))
  let points = $derived((dataset?.messages ?? []).filter(message => message.point && message.members.some(id => matchingIds.has(id))))
  let inspected = $derived(selection ? byId.get(selection) ?? matched.find(record => index.get(record.id)?.representative === selection) : undefined)
  let postedDay = $derived.by(() => {
    const date = filters.find(filter => filter.category === 'date')
    const [field, from, to] = date?.value.split('/') ?? []
    return field === 'posted' && from === to ? from : ''
  })
  let groupPage = $state(0)
  let topicPage = $state(0)
  let topicExamples = $derived(points.filter(message => (message.topic ?? unassigned) === activeTopic)
    .flatMap(message => byId.get(message.representative) ?? matched.find(record => message.members.includes(record.id)) ?? []))

  function apply(filter: Filter) {
    filters = [...filters.filter(current => current.category !== filter.category), filter]
    page = 0
    groupPage = 0
    topicPage = 0
  }

  function clear(category?: Category) {
    filters = category ? filters.filter(filter => filter.category !== category) : []
    page = 0
    groupPage = 0
    topicPage = 0
    if (!category || category === 'topic') selection = undefined
  }

  function topic(id: string) {
    if (dataset) {
      selection = undefined
      apply({ category: 'topic', value: id, label: topicLabel(dataset, id) })
    }
  }

  function inspect(message: Message) {
    topic(message.topic ?? unassigned)
    selection = message.representative
  }

  function reset() {
    clear()
    query = ''
    mode = 'smart'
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
      issue = 'Preview paused. You can browse available records or resume.'
    }
  }

  async function collect(resume = false) {
    if (!resume) {
      if (!source) return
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
      await adapter.collect(resume ? { ...request, scenario: 'normal' } : request, run.signal, event => {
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
      }, resume ? collected : 0)
    } catch (error) {
      if (!run.signal.aborted && controller === run) issue = error instanceof Error ? error.message : 'Preview failed.'
    } finally {
      if (controller === run) {
        controller = undefined
        busy = false
      }
    }
  }

  async function importFile(event: Event) {
    const target = event.currentTarget as HTMLInputElement
    const file = target.files?.[0]
    target.value = ''
    if (!file) return
    entryError = ''
    try {
      const imported = parseImport(file.name, await file.text())
      stop()
      issue = ''
      request = undefined
      reset()
      dataset = imported
      stage = 'browsing'
    } catch (error) {
      entryError = error instanceof Error ? error.message : 'Unable to read this file.'
    }
  }

  async function validate() {
    const generation = ++keyGeneration
    const candidate = keyDraft.trim()
    checking = true
    keyIssue = ''
    if (!await adapter.validateKey(candidate)) {
      if (generation !== keyGeneration) return
      checking = false
      keyIssue = 'That value did not pass the preview format check. Enter 8–128 letters, numbers, hyphens, or underscores.'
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
    try { localStorage.removeItem(keyName) }
    catch { keyIssue = 'Local storage is unavailable. Disconnected for this session.' }
  }

  function choose(category: Category, value: string, label = value) {
    if (value) apply({ category, value, label })
    else clear(category)
  }
</script>

<a class="skip" href="#main">Skip to content</a>
<header class="site-header">
  <div class="header-inner">
    <button class="brand" onclick={home}>Public Comment Explorer</button>
    <div class="controls header-controls">
      <button onclick={() => fileInput.click()}>Import CSV / JSON</button>
      <button aria-expanded={keyOpen} onclick={() => keyOpen = !keyOpen}>
        <span class={["status-dot", { connected: connection }]}></span>{connection ? 'Preview connected' : 'Demo mode'}
      </button>
    </div>
  </div>
</header>

<main id="main" tabindex="-1">
  <input type="file" hidden accept=".csv,.json,text/csv,application/json" bind:this={fileInput} onchange={importFile}>
  {#if keyOpen}
    <section class="connection" aria-label="API connection">
      <h2>API connection</h2>
      <p>Register for a free key, verify your email, then retrieve the key in the GSA email. You can use a sample value here: validation and connection are simulated.</p>
      <p><a href="https://open.gsa.gov/api/regulationsgov/">Get a key from GSA</a></p>
      <form class="controls" onsubmit={event => { event.preventDefault(); void validate() }}>
        <label>API key <input type="password" bind:value={keyDraft} autocomplete="off" required></label>
        <label class="check"><input type="checkbox" bind:checked={remember}> Remember preview connection on this device</label>
        <button disabled={checking} class="primary">{checking ? 'Checking…' : connection ? 'Change key' : 'Validate key'}</button>
        {#if connection}<button type="button" onclick={disconnect}>Disconnect</button>{/if}
      </form>
      {#if keyIssue}<p role="alert" class="notice">{keyIssue}</p>{/if}
    </section>
  {/if}
  {#if entryError}<p role="alert" class="notice">{entryError}</p>{/if}

  {#if !dataset}
    <section class="hero">
      <h1>Explore public comments</h1>
      <p>See when comments arrived, find repeated messages, and follow themes back to individual submissions.</p>
    </section>
    <div class="entry-grid">
      <section class="entry">
        <h2>Explore a regulation</h2>
        <p class="muted">Collection is simulated in this preview. Official records are available on Regulations.gov.</p>
        <form onsubmit={event => { event.preventDefault(); resolve() }}>
          <label>Docket ID, document ID, or Regulations.gov URL
            <input bind:value={input} placeholder="EPA-HQ-OAR-2024-0001" oninput={() => { source = undefined; needsConfirm = false }} required>
          </label>
          <button type="submit" class="primary">Resolve record</button>
        </form>
        {#if source}
          <div class="resolved">
            <h3>{source.title}</h3>
            <p><a href={source.url}>Open official {source.kind}</a> · Title lookup is simulated.</p>
            <form onsubmit={event => { event.preventDefault(); void collect() }}>
              <div class="controls">
                <label>Collection scope <select bind:value={scope}><option value="docket">Whole docket</option>{#if source.kind === 'document'}<option value="document">This document</option>{/if}</select></label>
                <label>Record limit <input type="number" min="1" max="100000" bind:value={limit} required></label>
                <label>Posted on or after <input type="date" bind:value={since}></label>
                <label>Preview behavior <select bind:value={scenario}><option value="normal">Normal</option><option value="offline">Offline</option><option value="rate-limit">Rate limit</option><option value="model-unavailable">Model unavailable</option></select></label>
              </div>
              <p class="muted small">Live demo keys are for small collections. Larger live collections will require a personal key.</p>
              {#if needsConfirm}<p class="notice">A collection of {limit.toLocaleString()} records may take time and use substantial API quota when live. This preview supplies up to 40 synthetic records.</p>{/if}
              <button class="primary" disabled={busy}>{needsConfirm ? 'Confirm preview collection' : 'Start preview collection'}</button>
            </form>
          </div>
        {/if}
      </section>
      <section class="entry sample">
        <span class="tag">Synthetic example</span>
        <h2>Drinking water rate notices</h2>
        <p>Explore 40 fictional submissions about rate increases, language access, and reporting for small utilities.</p>
        <button class="primary" onclick={openExample}>Open example</button>
        <p class="small muted">Snapshot dated April 30, 2025 · Two fictional documents · No API key needed</p>
      </section>
      <section class="entry import">
        <h2>Import your data</h2>
        <p>Open a comment CSV or JSON file from your device. Browse inline text, posting dates, and available metadata.</p>
        <button onclick={() => fileInput.click()}>Choose a file</button>
        <p class="small muted">Files stay in this browser session.</p>
      </section>
    </div>
  {/if}

  {#if busy || issue}
    <section class="progress" aria-label="Collection progress">
      {#if busy}
        <p role="status">{expected ? `${collected} of ${expected} synthetic records collected` : 'Preparing preview collection'}{stage ? ` · ${stages[stage]}` : ''}</p>
        {#if expected}<progress max={expected} value={collected} aria-label="Records collected"></progress>{/if}
        <button onclick={stop}>Pause collection</button>
      {:else}
        <p role="status">{issue}</p>
        {#if request}<button onclick={() => void collect(true)}>{collected ? 'Resume preview' : 'Retry preview'}</button>{/if}
      {/if}
    </section>
  {/if}

  {#if dataset}
    <section class="dataset-head">
      <div class="dataset-copy">
        <span class="tag">{dataset.origin === 'synthetic' ? 'Synthetic preview' : 'Local import'}{dataset.partial ? ' · Partial collection' : ''}</span>
        <h1>{dataset.title}</h1>
        <p>{dataset.description}</p>
        {#if dataset.snapshot}<p class="small muted">Snapshot <time datetime={dataset.snapshot}>{dataset.snapshot}</time></p>{/if}
        {#if dataset.source}<a href={dataset.source}>Requested official record</a>{/if}
      </div>
      <div class="export" aria-label="Export comments">
        <label>Export scope <select bind:value={exportScope}><option value="filtered">Filtered ({matched.length})</option><option value="all">All loaded ({records.length})</option></select></label>
        <div class="controls"><button onclick={() => download(exportScope === 'all' ? records : matched, 'csv')}>Export CSV</button>
          <button onclick={() => download(exportScope === 'all' ? records : matched, 'json')}>Export JSON</button></div>
      </div>
    </section>

    <div class="view-switch">
      <nav aria-label="Analysis views">
        {#each views as name (name)}
          <button aria-current={view === name ? 'page' : undefined} onclick={() => view = name}>{name}</button>
        {/each}
      </nav>
      <div class="filters" aria-label="Active filters">
        <strong aria-live="polite">{matched.length} of {records.length} loaded records</strong>
        {#each filters as filter (filter.category)}
          <button class="chip" aria-label={`Remove ${filter.category} filter: ${filter.label}`} onclick={() => clear(filter.category)}>{filter.label} <span aria-hidden="true">×</span></button>
        {/each}
        {#if filters.length}<button class="link" onclick={() => clear()}>Clear all</button>{/if}
      </div>
    </div>

    {#if view === 'Overview'}
      <section aria-label="Overview" class="view">
        <h2>At a glance</h2>
        <div class="metrics">
          <div><strong>{records.length}</strong><span>Collected records{dataset.partial ? ' so far' : ''}</span></div>
          <div><strong>{grouped && inline ? `${percent(repeats, inline)}%` : '—'}</strong><span>Repeated-text share</span></div>
          <div><strong>{matched.length - inline}</strong><span>Without inline text in selection</span></div>
        </div>
        {#if grouped && inline}
          <div class="proportion" aria-hidden="true"><span style:width={`${percent(repeats, inline)}%`}></span></div>
          <p>{repeats} of {inline} selected comments with inline text belong to a repeated-text group. {inline - repeats} are outside those groups.</p>
        {:else}
          <p class="muted">{inline ? 'Repeated-text groups are unavailable for this selection.' : 'There is no inline text in this selection.'}</p>
        {/if}
        <p class="muted small">{attachmentTotal} known attachments in the selection. Attachment contents are outside this analysis.</p>
        <Timeline records={matched} {dataset} {index} {apply} {grouped} />
      </section>
    {:else if view === 'Form Letters'}
      <section class="view" aria-label="Form Letters">
        <h2>Repeated messages</h2>
        <p class="muted">Share is based on the {inline} selected submissions with inline text. Every group member, including its representative, counts once.</p>
        {#if !grouped}<p class="empty">Repeated-text groups are unavailable. You can browse the original records in Comments.</p>
        {:else if !rankedGroups.length}<p class="empty">No repeated-text groups in this selection.</p>{/if}
        <div class="ranked">
          {#each rankedGroups as { message, count } (message.representative)}
            {const excerpt = $derived(byId.get(message.representative)?.text ?? matched.find(record => message.members.includes(record.id))?.text ?? message.representative)}
            <button class="rank-row" aria-pressed={activeGroup?.message === message} onclick={() => choose('group', message.groupId!, `Group · ${clip(excerpt, 55)}`)}>
              <span>“{clip(excerpt)}”</span><strong>{count} · {percent(count, inline)}%</strong>
              <span class="rank-track" aria-hidden="true"><i style:width={`${percent(count, inline)}%`}></i></span>
            </button>
          {/each}
        </div>
        {#if activeGroup}
          {const representative = $derived(byId.get(activeGroup.message.representative))}
          <h3>Representative comment</h3>
          {#if representative}<CommentCard record={representative} expanded />{:else}<p>Representative record is outside this collection.</p>{/if}
          <h3>Matching submissions ({activeGroup.count})</h3>
          {#each matched.filter(record => activeGroup.message.members.includes(record.id)).slice(groupPage * pageSize, (groupPage + 1) * pageSize) as record (record.id)}
            <CommentCard {record} />
          {/each}
          {#if activeGroup.count > pageSize}
            <div class="controls pager"><button disabled={!groupPage} onclick={() => groupPage--}>Previous</button><span>Page {groupPage + 1}</span><button disabled={(groupPage + 1) * pageSize >= activeGroup.count} onclick={() => groupPage++}>Next</button></div>
          {/if}
          <button class="link" onclick={() => view = 'Overview'}>View selected group activity</button>
        {/if}
      </section>
    {:else if view === 'Topics'}
      <section class="view" aria-label="Topics">
        {#if !dataset.topics.length}
          <h2>Topics</h2><p class="empty">Topic assignments and map coordinates are unavailable. You can still browse and search comments.</p>
        {:else}
          <TopicMap {dataset} {points} representatives={byId} selected={selection} selectedTopic={activeTopic} {inspect} selectTopics={topic} />
          {#if inspected && selection}
            <h3>Inspected message</h3><CommentCard record={inspected} expanded />
          {/if}
          <div class="section-head topic-head">
            <div><h2>Topics in this selection</h2><p class="muted">Ranked by share of {topicTotal} {distinct ? 'distinct messages' : 'submissions with inline text'}. Each message has one primary topic and may discuss several issues.</p></div>
            <label>Count by <select bind:value={distinct}><option value={true}>Distinct messages</option><option value={false}>All submissions</option></select></label>
          </div>
          <div class="ranked">
            {#each rankedTopics as item (item.id)}
              <button class="rank-row" aria-pressed={activeTopic === item.id} disabled={!item.count} onclick={() => topic(item.id)}>
                <span><i class="swatch" style:background={item.color}></i>{item.keywords.join(' · ')}</span><strong>{item.count} · {percent(item.count, topicTotal)}%</strong>
                <span class="rank-track" aria-hidden="true"><i style:width={`${percent(item.count, topicTotal)}%`} style:background={item.color}></i></span>
              </button>
            {/each}
          </div>
          {#if activeTopic}
            <h3>Representative comments</h3>
            {#each topicExamples.slice(topicPage * pageSize, (topicPage + 1) * pageSize) as record (record.id)}
              <CommentCard {record} expanded />
            {/each}
            {#if topicExamples.length > pageSize}
              <div class="controls pager"><button disabled={!topicPage} onclick={() => topicPage--}>Previous</button><span>Page {topicPage + 1}</span><button disabled={(topicPage + 1) * pageSize >= topicExamples.length} onclick={() => topicPage++}>Next</button></div>
            {/if}
            <button class="link" onclick={() => view = 'Overview'}>View selected topic activity</button>
          {/if}
        {/if}
      </section>
    {:else}
      <section class="view" aria-label="Comments">
        <h2>Original comments</h2>
        <div class="search-panel">
          <div class="controls search-controls">
            <label>Search mode <select value={smartReady ? mode : 'exact'} onchange={event => { mode = event.currentTarget.value as typeof mode; page = 0 }}>
              <option value="smart" disabled={!smartReady}>Smart search</option><option value="exact">Exact keyword or phrase</option>
            </select></label>
            <label class="query">Search inline text <input type="search" bind:value={query} oninput={() => page = 0} placeholder={smartReady && mode === 'smart' ? 'Try bill assistance' : 'Enter a keyword or phrase'}></label>
          </div>
          {#if smartReady && mode === 'smart'}
            <p class="muted small">Smart search combines keywords with similarity in meaning. This preview returns a bounded list of ranked examples for
              {#each Object.keys(dataset.smartQueries) as item (item)}<button class="link example-query" onclick={() => { query = item; page = 0 }}>{item}</button>{/each}
            </p>
          {:else}<p class="muted small">Exact search matches a literal phrase in inline text, ignoring case.</p>{/if}
          <details class="filter-options">
            <summary>Filter comments</summary>
            <p class="muted small">Filters intersect. Choosing another value in the same category replaces it.</p>
            <div class="controls">
              <label>Posted date <input type="date" value={postedDay}
                onchange={event => { const day = event.currentTarget.value; choose('date', day ? `posted/${day}/${day}` : '', `Posted ${day}`) }}></label>
              <label>Topic <select value={activeTopic ?? ''} onchange={event => { const id = event.currentTarget.value; if (id) topic(id); else clear('topic') }}>
                <option value="">Any topic</option>{#if dataset.topics.length}{#each [...dataset.topics.map(item => item.id), unassigned] as id (id)}<option value={id}>{topicLabel(dataset, id)}</option>{/each}{/if}
              </select></label>
              <label>Repeated-text group <select value={filters.find(filter => filter.category === 'group')?.value ?? ''} onchange={event => choose('group', event.currentTarget.value, `Group · ${event.currentTarget.value}`)}>
                <option value="">Any group</option>
                {#each dataset.messages.filter(message => message.groupId) as message (message.representative)}
                  <option value={message.groupId}>{clip(byId.get(message.representative)?.text ?? message.representative, 65)}</option>
                {/each}
              </select></label>
              <label>Parent document <select value={filters.find(filter => filter.category === 'parent')?.value ?? ''} onchange={event => choose('parent', event.currentTarget.value)}>
                <option value="">Any document</option>{#each [...new Set(records.flatMap(record => record.parent ?? []))].sort() as id (id)}<option value={id}>{id}</option>{/each}
              </select></label>
              <label>Organization <select value={filters.find(filter => filter.category === 'organization')?.value ?? ''} onchange={event => choose('organization', event.currentTarget.value)}>
                <option value="">Any organization</option>{#each [...new Set(records.flatMap(record => record.organization ?? []))].sort() as name (name)}<option value={name}>{name}</option>{/each}
              </select></label>
              <label>Attachments <select value={filters.find(filter => filter.category === 'attachment')?.value ?? ''} onchange={event => choose('attachment', event.currentTarget.value, event.currentTarget.value === 'yes' ? 'Has attachments' : 'Zero attachments')}>
                <option value="">Any attachment status</option><option value="yes">Has attachments</option><option value="no">Zero attachments</option>
              </select></label>
            </div>
          </details>
        </div>
        <div class="section-head results-head">
          <p aria-live="polite"><strong>{returned.length}</strong> {query.trim() && smartReady && mode === 'smart' ? 'returned submissions' : 'matching submissions'}{collapse && entries.length !== returned.length ? ` · ${entries.length} visible entries` : ''}</p>
          <div class="controls">
            <label>Sort <select bind:value={sort} onchange={() => page = 0}><option value="relevance">{query.trim() && smartReady && mode === 'smart' ? 'Smart ranking' : 'Original order'}</option><option value="newest">Newest posted</option><option value="oldest">Oldest posted</option></select></label>
            <label class="check"><input type="checkbox" bind:checked={collapse} onchange={() => page = 0}> Group similar results</label>
          </div>
        </div>
        {#if !entries.length}<p class="empty">No comments match this search and selection.</p>{/if}
        {#each entries.slice(currentPage * pageSize, (currentPage + 1) * pageSize) as members (members[0].id)}
          <CommentCard record={members[0]} query={query.trim()} />
          {#if members.length > 1}
            <details class="similar"><summary>{members.length - 1} more matching {members.length === 2 ? 'submission' : 'submissions'}</summary>
              {#each members.slice(1) as record (record.id)}<CommentCard {record} query={query.trim()} />{/each}
            </details>
          {/if}
        {/each}
        {#if lastPage}
          <div class="controls pager"><button disabled={!currentPage} onclick={() => page = currentPage - 1}>Previous</button>
            <span>Page {currentPage + 1} of {lastPage + 1}</span><button disabled={currentPage === lastPage} onclick={() => page = currentPage + 1}>Next</button></div>
        {/if}
      </section>
    {/if}
  {/if}
</main>
<footer>Public Comment Explorer <span>·</span> <a href="https://www.regulations.gov/">Official records on Regulations.gov</a></footer>
