<script lang="ts">
  import { onMount } from 'svelte'
  import ActivityPreview from './ActivityPreview.svelte'
  import type { Dataset } from './contracts'
  import { publishedCoverage, sampleKind, snapshotSourceTotal } from './coverage'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import {
    categories,
    discussionMetric,
    loadDiscovery,
    loadFeatured,
    loadPublishedSnapshot,
  } from './discovery'
  import type { Category, Featured } from './discovery'

  let {
    open,
    load,
    busy,
    showSyntheticExample = $bindable(false),
  }: {
    open: (id?: string) => void
    load: (id: string) => void
    busy: boolean
    showSyntheticExample: boolean
  } = $props()
  const categoryKeys = Object.keys(categories) as Category[]
  let category = $state<Category>()
  let feed = $state<Awaited<ReturnType<typeof loadDiscovery>>>()
  let featured = $state<Featured[]>([])
  let status = $state('Loading discussions…')
  let featuredError = $state(false)
  let lead = $state<Dataset>()
  let leadPending = $state(false)
  let featuredLead = $derived(featured[0])
  let feedPending = $state(true)
  let featuredPending = $state(true)
  let featuredByDocument = $derived(new Map(featured.map((item) => [item.document, item])))
  let selectedCategory = $derived(
    category ??
      categoryKeys.find((key) => feed?.categories[key].some((row) => featuredByDocument.has(row.id))) ??
      categoryKeys.find((key) => feed?.categories[key].length) ??
      'active',
  )
  let ranked = $derived(feed?.categories[selectedCategory] ?? [])

  $effect(() => {
    showSyntheticExample =
      !feedPending &&
      !featuredPending &&
      !featured.length &&
      !Object.values(feed?.categories ?? {}).some((rows) => rows.length)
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
</script>

{#if featuredLead || lead}
  <section class="featured-analysis" aria-label="Featured analysis">
    <div class="featured-heading">
      <span class="tag">Featured analysis</span>
      <h2>{featuredLead?.title ?? lead?.title}</h2>
    </div>
    <div class="featured-details">
      <p class="small">
        {publishedCoverage(
          featuredLead?.records ?? lead?.records.length ?? 0,
          featuredLead?.sourceTotal ?? snapshotSourceTotal(lead),
        )}
        · Published snapshot · {featuredLead?.date ?? lead?.snapshot}
      </p>
      <p>{featuredLead?.insight ?? lead?.description}</p>
      <button class="link" disabled={busy} onclick={() => open(featuredLead?.id)}>
        {featuredLead ? 'Explore docket →' : 'Open public snapshot'}
      </button>
    </div>
    {#if lead}
      <ActivityPreview
        records={lead.records}
        coverage={publishedCoverage(lead.records.length, snapshotSourceTotal(lead))}
        sample={sampleKind(lead)}
        postedCounts={lead.postedCounts}
      />
    {:else if leadPending}
      <p class="muted" role="status"><LoadingIndicator />Loading posting activity…</p>
    {/if}
  </section>
  {#if featured.length > 1}
    <details class="other-analyses">
      <summary>More published analyses</summary>
      <ul>
        {#each featured.slice(1) as item (item.id)}
          <li>
            <button class="link" disabled={busy} onclick={() => open(item.id)}>{item.title}</button>
            <span class="muted small">{publishedCoverage(item.records, item.sourceTotal)} · {item.date}</span>
          </li>
        {/each}
      </ul>
    </details>
  {/if}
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
      : ''}. For other topics, search the official catalog and copy a docket or document URL back here.
  </p>
  {#if status}
    <p class="muted" role="status">
      {#if feedPending}<LoadingIndicator />{/if}{status}
    </p>
  {:else if feed}
    <div class="discovery-tabs" role="group" aria-label="Discovery category">
      {#each categoryKeys as key (key)}
        <button aria-pressed={selectedCategory === key} onclick={() => (category = key)}>
          {categories[key]}
        </button>
      {/each}
    </div>
    <p class="small muted discovery-date">
      Seven-day window ending before {feed.endExclusive} UTC
      {#if Date.now() - Date.parse(feed.generatedAt) > 2 * 86400000}
        · Feed may be out of date{/if}
    </p>
    {#if featuredPending}
      <p role="status" class="muted"><LoadingIndicator />Checking for published comments…</p>
    {:else if !ranked.length}
      <p role="status">No discussions qualified for this category.</p>
    {:else}
      <ol class="discussion-list">
        {#each ranked as row (row.id)}
          {const item = $derived(featuredByDocument.get(row.id))}
          <li>
            <div>
              {#if item}<button class="link discussion-title" disabled={busy} onclick={() => open(item.id)}>
                  {row.title}
                </button>
              {:else}<a class="discussion-title" href={row.url}>{row.title}</a>{/if}
              <p class="small muted">
                {row.id} · {row.agency} · {item ? 'Published snapshot' : 'Collection required'}
              </p>
            </div>
            <p class="discussion-metric">
              {discussionMetric(selectedCategory, row)}
              {#if selectedCategory === 'repeated' || selectedCategory === 'diverse'}
                <span class="muted small"> · {(row.topicAnalyzedAt ?? row.analyzedAt)?.slice(0, 10)}</span>
              {/if}
            </p>
            {#if item}<button class="row-action" disabled={busy} onclick={() => open(item.id)}>
                Explore →
              </button>
            {:else}<button class="row-action" disabled={busy} onclick={() => load(row.id)}>
                Open document
              </button>{/if}
          </li>
        {/each}
      </ol>
    {/if}
  {/if}
</section>
