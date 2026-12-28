<script lang="ts">
  import { onMount, tick } from 'svelte'
  import ActivityPreview from './ActivityPreview.svelte'
  import type { Dataset } from './contracts'
  import { legacyNote, publishedCoverage, sampleKind, snapshotSourceTotal } from './coverage'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import { commentPeriod, formatDay } from './docket'
  import { comments, fullCoverage } from './full'
  import { selectQuotes } from './quotes'
  import { analysisHref, officialDocument, plainClick } from './links'
  import {
    categories,
    discussionMetric,
    loadDiscovery,
    loadFeatured,
    loadPublishedSnapshot,
    visibleRows,
  } from './discovery'
  import type { Category, Featured } from './discovery'

  let {
    open,
    load,
    busy,
    showSyntheticExample = $bindable(false),
    returnTo,
  }: {
    open: (id?: string) => void
    load: (id: string) => void
    busy: boolean
    showSyntheticExample: boolean
    /** The scroll position to restore once the page has its full height again. */
    returnTo?: number
  } = $props()
  const categoryKeys = Object.keys(categories) as Category[]
  let category = $state<Category>()
  let feed = $state<Awaited<ReturnType<typeof loadDiscovery>>>()
  let featured = $state<Featured[]>([])
  let status = $state('Loading discussions…')
  let featuredError = $state(false)
  let lead = $state<Dataset>()
  let leadPending = $state(false)
  // An older sample has no chart, so its text takes the whole card.
  let legacyLead = $derived(sampleKind(lead) === 'legacy-sample')
  let featuredLead = $derived(featured[0])
  let leadQuote = $derived(lead ? selectQuotes(lead.records, lead.messages, lead.topics)[0] : undefined)
  const firstShown = 8
  let filter = $state('')
  let showAll = $state(false)
  let returned = false
  let found = $derived.by(() => {
    const words = filter.toLocaleLowerCase().split(/\s+/).filter(Boolean)
    return featured.filter((item) => {
      const text = `${item.title} ${item.agency} ${item.insight} ${item.document}`.toLocaleLowerCase()
      return words.every((word) => text.includes(word))
    })
  })
  let listed = $derived(showAll || filter.trim() ? found : found.slice(0, firstShown))
  let leadCoverage = $derived(
    lead?.fullAnalysis
      ? fullCoverage(lead.fullAnalysis, lead.records.length)
      : publishedCoverage(
          featuredLead?.records ?? lead?.records.length ?? 0,
          featuredLead?.sourceTotal ?? snapshotSourceTotal(lead),
        ),
  )
  let feedPending = $state(true)
  let featuredPending = $state(true)
  let featuredByDocument = $derived(new Map(featured.map((item) => [item.document, item])))
  let rows = $derived(feed ? visibleRows(feed.categories) : undefined)
  let shownCategories = $derived(categoryKeys.filter((key) => rows?.[key].length))
  let selectedCategory = $derived(
    (category && shownCategories.includes(category) ? category : undefined) ??
      shownCategories.find((key) => rows![key].some((row) => featuredByDocument.has(row.id))) ??
      shownCategories[0] ??
      'active',
  )
  // Rows with a published analysis lead. The sort is stable, so feed order holds otherwise.
  let ranked = $derived(
    [...(rows?.[selectedCategory] ?? [])].sort(
      (a, b) => Number(featuredByDocument.has(b.id)) - Number(featuredByDocument.has(a.id)),
    ),
  )

  async function revealAll() {
    showAll = true
    await tick()
    // The button is gone, so keep keyboard users at the first newly shown analysis.
    document.querySelectorAll<HTMLAnchorElement>('.library h3 a')[firstShown]?.focus()
  }

  function openHere(event: MouseEvent, id?: string) {
    if (!plainClick(event)) return
    event.preventDefault()
    if (!busy) open(id)
  }

  $effect(() => {
    showSyntheticExample =
      !feedPending &&
      !featuredPending &&
      !featured.length &&
      !categoryKeys.some((key) => feed?.categories[key].length)
  })

  onMount(() => {
    const controller = new AbortController()
    void loadDiscovery(controller.signal)
      .then((loaded) => {
        feed = loaded
        status = loaded ? '' : 'Discovery is currently unavailable.'
      })
      .catch(() => {
        if (!controller.signal.aborted) status = 'Could not load discussions.'
      })
      .finally(() => {
        if (!controller.signal.aborted) feedPending = false
      })
    void loadFeatured(controller.signal)
      .catch(() => {
        if (!controller.signal.aborted) featuredError = true
        return []
      })
      .then((loaded) => {
        if (controller.signal.aborted) return
        featured = loaded
        if (!loaded.length && !import.meta.env.EXPLORER_HAS_SNAPSHOT) return
        leadPending = true
        void loadPublishedSnapshot(loaded[0], controller.signal)
          .then((snapshot) => {
            lead = snapshot
          })
          .catch(() => {
            if (!controller.signal.aborted) featuredError = true
          })
          .finally(() => {
            if (!controller.signal.aborted) leadPending = false
          })
      })
      .finally(() => {
        if (!controller.signal.aborted) featuredPending = false
      })
    return () => controller.abort()
  })

  // The browser restores the position before this content loads, when the page is still too short.
  onMount(() => {
    const stop = () => (returned = true)
    const events = ['wheel', 'touchmove', 'keydown']
    for (const event of events) window.addEventListener(event, stop, { passive: true, once: true })
    return () => {
      for (const event of events) window.removeEventListener(event, stop)
    }
  })
  $effect(() => {
    if (returned || returnTo === undefined || feedPending || featuredPending || leadPending) return
    returned = true
    const top = returnTo
    void tick().then(() => window.scrollTo(0, top))
  })
</script>

{#snippet analysisActions(id: string | undefined, officialUrl: string | undefined)}
  <p class="analysis-actions">
    <a class="button-link primary" href={analysisHref(id)} onclick={(event) => openHere(event, id)}>
      Explore the analysis
    </a>
    {#if officialUrl}<a class="small" href={officialUrl}>Official page on Regulations.gov</a>{/if}
  </p>
{/snippet}

{#if featuredLead || lead}
  <section class="featured-analysis" aria-label="Featured analysis">
    <div class="featured-heading">
      <span class="tag">Featured analysis</span>
      <h2>
        <a href={analysisHref(featuredLead?.id)} onclick={(event) => openHere(event, featuredLead?.id)}>
          {featuredLead?.title ?? lead?.title}
        </a>
      </h2>
    </div>
    <div class={['featured-details', { wide: legacyLead }]}>
      <p class="small">
        {leadCoverage}
        · Published snapshot · {formatDay(featuredLead?.date ?? lead?.snapshot ?? '', 'short')}
      </p>
      <p>{featuredLead?.insight.replaceAll("'", '’') ?? lead?.description}</p>
      {#if legacyLead}<p class="muted small">{legacyNote}</p>{/if}
      {#if leadQuote}
        <figure class="lead-quote">
          <blockquote>“{leadQuote.text}”</blockquote>
          <figcaption class="small muted">
            Selected by rule from comments that mention personal experience. Not a summary of opinion.
          </figcaption>
        </figure>
      {/if}
      {@render analysisActions(
        featuredLead?.id,
        featuredLead ? officialDocument(featuredLead.document) : lead?.source,
      )}
    </div>
    {#if lead && !legacyLead}
      <ActivityPreview
        records={lead.records}
        coverage={lead.fullAnalysis
          ? leadCoverage
          : publishedCoverage(lead.records.length, snapshotSourceTotal(lead))}
        sample={sampleKind(lead)}
        postedCounts={lead.postedCounts}
      />
    {:else if !lead && leadPending}
      <p class="muted" role="status"><LoadingIndicator />Loading posting activity…</p>
    {/if}
  </section>
{/if}
{#if featured.length > 1}
  <section class="library" aria-labelledby="library-heading">
    <h2 id="library-heading">All analyses</h2>
    {#if featured.length > firstShown}
      <label class="library-filter">
        Filter analyses by title, agency or finding
        <input type="search" bind:value={filter} />
      </label>
      <p class="small muted" role="status">
        {filter.trim()
          ? `${found.length} of ${featured.length} analyses match.`
          : `${featured.length} analyses.`}
      </p>
    {/if}
    <ul class="analysis-cards" aria-label="Published analyses">
      {#each listed as item (item.id)}
        <li>
          <h3>
            <a href={analysisHref(item.id)} onclick={(event) => openHere(event, item.id)}>{item.title}</a>
          </h3>
          <p class="muted small">
            {item.agency} · {comments(item.sourceTotal ?? item.records)}
            {#if item.commentEnd}<br />{commentPeriod(item.commentEnd)}{/if}
          </p>
          <p class="small">{item.insight.replaceAll("'", '’')}</p>
        </li>
      {/each}
    </ul>
    {#if listed.length < found.length}
      <button onclick={() => void revealAll()}>Show all {found.length}</button>
    {/if}
  </section>
{/if}
{#if featuredError}<p class="muted small" role="status">Some featured data could not be loaded.</p>{/if}

<section class="discovery-section">
  <div class="module-head">
    <h2>Recent docket highlights</h2>
    <a href="https://www.regulations.gov/search" target="_blank" rel="noopener">
      Search all dockets on Regulations.gov
    </a>
  </div>
  <p class="small muted">
    Selected highlights{feed
      ? ` from ${feed.candidateCount.toLocaleString()} observed federal documents`
      : ''}. For other topics, use the search box above.
  </p>
  {#if status}
    <p class="muted" role="status">
      {#if feedPending}<LoadingIndicator />{/if}{status}
    </p>
  {:else if feed}
    {#if !shownCategories.length}
      <p role="status">No recent docket highlights are available right now.</p>
    {:else}
      <div class="discovery-tabs" role="group" aria-label="Discovery category">
        {#each shownCategories as key (key)}
          <button aria-pressed={selectedCategory === key} onclick={() => (category = key)}>
            {categories[key]}
          </button>
        {/each}
      </div>
      <p class="small muted discovery-date">
        Seven-day window ending before {formatDay(feed.endExclusive, 'short')} UTC
        {#if Date.now() - Date.parse(feed.generatedAt) > 2 * 86400000}
          · Feed may be out of date{/if}
      </p>
      {#if featuredPending}
        <p role="status" class="muted"><LoadingIndicator />Checking for published comments…</p>
      {:else}
        <ol class="discussion-list">
          {#each ranked as row (row.id)}
            {const item = $derived(featuredByDocument.get(row.id))}
            <li>
              <div>
                {#if item}
                  <a
                    class="discussion-title"
                    href={analysisHref(item.id)}
                    onclick={(event) => openHere(event, item.id)}
                  >
                    {row.title}
                  </a>
                {:else}
                  <button class="link discussion-title" disabled={busy} onclick={() => load(row.id)}>
                    {row.title}
                  </button>
                {/if}
                <p class="small muted">
                  {row.id} · {row.agency} · {item ? 'Published snapshot' : 'No analysis yet'}
                </p>
              </div>
              <p class="discussion-metric">
                {discussionMetric(selectedCategory, row)}
              </p>
              <a class="row-official small" href={row.url}>
                Official page<span class="sr-only"> for {row.id}</span>
              </a>
            </li>
          {/each}
        </ol>
      {/if}
    {/if}
  {/if}
</section>
