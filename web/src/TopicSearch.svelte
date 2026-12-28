<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import { formatDay } from './docket'
  import {
    categories,
    loadDiscovery,
    loadFeatured,
    type Category,
    type Discussion,
    type Featured,
  } from './discovery'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import { analysisHref, officialDocument, plainClick } from './links'
  import { documentPattern } from './references'
  import {
    docketOf,
    localMatches,
    officialSearch,
    onePerDocket,
    searchDocuments,
    SearchKeyError,
    SearchLimitError,
    type DocumentResult,
  } from './search'

  let {
    term,
    submitted,
    apiKey,
    personalKey,
    open,
    load,
    onconnect,
    busy = false,
  }: {
    term: string
    /** Set only when the form is submitted, so typing never sends a request. */
    submitted?: { term: string }
    apiKey: string
    personalKey: boolean
    open: (id?: string) => void
    load: (id: string) => void
    onconnect: () => void
    busy?: boolean
  } = $props()

  let featured = $state.raw<Featured[]>([])
  let rows = $state.raw<Discussion[]>([])
  let results = $state.raw<DocumentResult[]>()
  let phase = $state<'idle' | 'loading' | 'done' | 'limit' | 'key' | 'failed'>('idle')

  onMount(() => {
    const controller = new AbortController()
    void loadFeatured(controller.signal)
      .then((value) => (featured = value))
      .catch(() => {})
    void loadDiscovery(controller.signal)
      .then((feed) => {
        if (feed) rows = (Object.keys(categories) as Category[]).flatMap((key) => feed.categories[key])
      })
      .catch(() => {})
    return () => controller.abort()
  })

  // A new submission, edited text or leaving the page aborts the earlier request.
  $effect(() => {
    const query = submitted
    results = undefined
    phase = 'idle'
    if (!query) return
    phase = 'loading'
    const controller = new AbortController()
    void searchDocuments(
      query.term,
      untrack(() => apiKey),
      controller.signal,
    )
      .then((value) => {
        if (controller.signal.aborted) return
        results = value
        phase = 'done'
      })
      .catch((error) => {
        if (controller.signal.aborted) return
        phase =
          error instanceof SearchLimitError ? 'limit' : error instanceof SearchKeyError ? 'key' : 'failed'
      })
    return () => controller.abort()
  })

  let local = $derived(localMatches(term, featured, rows))
  let localCount = $derived(local.analyses.length + local.others.length)
  let remote = $derived(results ? onePerDocket(results, featured) : [])
  let byDocument = $derived(new Map(remote.map((item) => [item.id, item])))
  // Documents already listed from Explorer's own data are not repeated.
  let shown = $derived(
    new Set([...local.analyses.map((item) => item.document), ...local.others.map((row) => row.id)]),
  )
  let further = $derived(remote.filter((item) => !shown.has(item.id)))
  let analysisByDocument = $derived(new Map(featured.map((item) => [item.document, item])))
  let analysisByDocket = $derived(new Map(featured.map((item) => [docketOf(item.document), item])))
  let message = $derived(
    phase === 'loading'
      ? 'Searching Regulations.gov…'
      : phase === 'limit'
        ? personalKey
          ? "Your API key's request limit has been reached. Try again later or use the official search."
          : "You've reached the limit for searching without a key. You can still paste a docket ID or URL to load its comments."
        : phase === 'key'
          ? 'Regulations.gov did not accept the API key.'
          : phase === 'failed'
            ? 'Regulations.gov could not be searched. Check your connection or use the official search.'
            : phase === 'done'
              ? further.length
                ? `${further.length} more ${further.length === 1 ? 'docket' : 'dockets'} from Regulations.gov.`
                : remote.length
                  ? 'Regulations.gov returned no other dockets.'
                  : localCount
                    ? 'No further results from Regulations.gov.'
                    : 'No results. Try different words.'
              : localCount
                ? `${localCount} ${localCount === 1 ? 'match' : 'matches'} in Explorer. Press Search to include Regulations.gov.`
                : '',
  )

  // Problems with Regulations.gov go below Explorer's own results, which still work.
  let problem = $derived(phase === 'limit' || phase === 'key' || phase === 'failed')

  function openHere(event: MouseEvent, id: string) {
    if (!plainClick(event)) return
    event.preventDefault()
    if (!busy) open(id)
  }
</script>

{#snippet details(item: DocumentResult | undefined)}
  {#if item}
    {[
      '',
      item.type,
      item.posted && `Posted ${formatDay(item.posted, 'short')}`,
      item.commentEnd && `Comment deadline ${formatDay(item.commentEnd, 'short')}`,
    ]
      .filter((part) => part !== undefined)
      .join(' · ')}
  {/if}
{/snippet}

{#snippet analysisActions(analysis: Featured, document: string)}
  <p class="analysis-actions">
    <a
      class="button-link primary"
      href={analysisHref(analysis.id)}
      onclick={(event) => openHere(event, analysis.id)}
    >
      Explore the analysis
    </a>
    {@render officialLink(document)}
  </p>
{/snippet}

{#snippet officialLink(id: string)}
  <a class="small" href={officialDocument(id)}>Official page<span class="sr-only"> for {id}</span></a>
{/snippet}

<section class="topic-search" aria-label="Search results">
  <!-- One live region, moved below the results by CSS so that its announcements are kept. -->
  <p role="status" class={['small muted', { problem, divided: problem && (localCount || further.length) }]}>
    {#if phase === 'loading'}<LoadingIndicator />{/if}{message}
  </p>
  {#if localCount || further.length}
    <ol>
      {#each local.analyses as item (item.id)}
        <li>
          <a class="result-title" href={analysisHref(item.id)} onclick={(event) => openHere(event, item.id)}>
            {item.title}
          </a>
          <p><span class="tag">Analysis available</span></p>
          <p class="small muted">
            {item.agency} · Published snapshot {formatDay(item.date, 'short')}{@render details(
              byDocument.get(item.document),
            )}
          </p>
          {@render analysisActions(item, item.document)}
        </li>
      {/each}
      {#each local.others as row (row.id)}
        <li>
          <button class="link result-title" disabled={busy} onclick={() => load(row.id)}>{row.title}</button>
          <p class="small muted">
            {row.agency} · No analysis yet{@render details(byDocument.get(row.id))}
          </p>
          {@render officialLink(row.id)}
        </li>
      {/each}
      {#each further as item (item.id)}
        {const analysis = $derived(analysisByDocument.get(item.id))}
        {const related = $derived(analysis ? undefined : analysisByDocket.get(item.docket))}
        {const elsewhere = $derived(!analysis && !documentPattern.test(item.id))}
        <li>
          {#if analysis}
            <a
              class="result-title"
              href={analysisHref(analysis.id)}
              onclick={(event) => openHere(event, analysis.id)}
            >
              {item.title}
            </a>
          {:else if elsewhere}
            <!-- Explorer cannot open this ID format, so the title goes to the official record. -->
            <a class="result-title" href={officialDocument(item.id)}>{item.title}</a>
          {:else}
            <button class="link result-title" disabled={busy} onclick={() => load(item.id)}>
              {item.title}
            </button>
          {/if}
          {#if analysis}<p><span class="tag">Analysis available</span></p>{/if}
          <p class="small muted">
            {item.agency} · {item.docket}{@render details(item)}{elsewhere
              ? ' · Opens on Regulations.gov'
              : ''}
          </p>
          {#if related}
            <a class="small" href={analysisHref(related.id)} onclick={(event) => openHere(event, related.id)}>
              Explore our analysis of this docket
            </a>
          {/if}
          {#if analysis}
            {@render analysisActions(analysis, item.id)}
          {:else if !elsewhere}
            {@render officialLink(item.id)}
          {/if}
        </li>
      {/each}
    </ol>
  {/if}
  {#if problem}
    <div class="controls problem-actions">
      {#if phase === 'key' || (phase === 'limit' && !personalKey)}
        <button onclick={onconnect}>{personalKey ? 'Change API key' : 'Use your own API key'}</button>
      {/if}
      <a href={officialSearch(term)}>Search on Regulations.gov</a>
    </div>
  {/if}
</section>

<style>
  .topic-search {
    max-width: 48rem;
    margin: 0.75rem auto 0;
    text-align: start;
    overflow-wrap: anywhere;
  }
  .topic-search {
    display: flex;
    flex-direction: column;
  }
  .problem {
    order: 1;
  }
  /* The notice moves below the results, so nothing is left above the first one to divide. */
  .problem + ol > li:first-child {
    border-top: 0;
  }
  .divided {
    max-width: none;
    margin-top: 0;
    padding-top: 0.55rem;
    border-top: 1px solid var(--line);
  }
  .problem-actions {
    order: 2;
    align-items: center;
  }
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    padding: 0.55rem 0;
    border-top: 1px solid var(--line);
  }
  .result-title {
    display: inline-block;
    min-height: 0;
    margin: 0;
    padding: 0.2rem 0;
    text-align: start;
    font-weight: 650;
  }
  li p {
    margin: 0.15rem 0;
  }
  li > a.small:last-child {
    display: inline-block;
    padding-block: 0.2rem;
  }
  li > a.small + a.small {
    margin-inline-start: 1rem;
  }
</style>
