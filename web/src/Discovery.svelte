<script lang="ts">
  import { onMount } from 'svelte'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import { categories, discussionMetric, loadDiscovery, loadFeatured } from './discovery'
  import type { Category, Discussion, Featured } from './discovery'

  let {
    open,
    busy,
    showSyntheticExample = $bindable(false),
  }: {
    open: (id: string, openComments?: boolean) => void
    busy: boolean
    showSyntheticExample: boolean
  } = $props()
  const categoryKeys = Object.keys(categories) as Category[]
  let category = $state<Category>()
  let feed = $state<Awaited<ReturnType<typeof loadDiscovery>>>()
  let featured = $state<Featured[]>([])
  let status = $state('Loading discussions…')
  let featuredError = $state(false)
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
  let available = $derived(ranked.filter((row) => featuredByDocument.has(row.id)))
  let awaitingSnapshot = $derived(ranked.filter((row) => !featuredByDocument.has(row.id)))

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
      .then((loaded) => {
        featured = loaded
      })
      .catch(() => {
        if (!controller.signal.aborted) featuredError = true
      })
      .finally(() => {
        if (!controller.signal.aborted) featuredPending = false
      })
    return () => controller.abort()
  })
</script>

{#snippet metadata(row: Discussion)}
  <p class="small muted">
    {row.agency} · Document · {discussionMetric(selectedCategory, row)}
    {#if selectedCategory === 'repeated' || selectedCategory === 'diverse'}
      · Analysis dated {(selectedCategory === 'diverse'
        ? (row.topicAnalyzedAt ?? row.analyzedAt)
        : row.analyzedAt
      )?.slice(0, 10)}
    {/if}
  </p>
{/snippet}

{#if featured.length || featuredError}
  <section class="discovery-section">
    <h2>Featured analyses</h2>
    {#if featuredError}<p role="status">Could not load featured analyses.</p>{/if}
    <div class="featured-grid">
      {#each featured as item (item.id)}
        <article class="entry">
          <h3>{item.title}</h3>
          <p class="muted">{item.agency} · Document snapshot · {item.date}</p>
          <p>{item.insight}</p>
          <p class="small muted">{item.records.toLocaleString()} published records · No API key needed</p>
          <button class="primary" disabled={busy} onclick={() => open(item.id)}>Open comments</button>
        </article>
      {/each}
    </div>
  </section>
{/if}

<section class="discovery-section">
  <h2>Discover discussions</h2>
  {#if status}
    <p class="muted" role="status">
      {#if feedPending}<LoadingIndicator />{/if}{status}
    </p>
  {:else if feed}
    <p class="muted">
      {feed.candidateCount} observed documents · Seven-day window ending before {feed.endExclusive} UTC
      {#if Date.now() - Date.parse(feed.generatedAt) > 2 * 86400000}
        · Feed may be out of date{/if}
    </p>
    <div class="controls" role="group" aria-label="Discovery category">
      {#each categoryKeys as key (key)}
        <button
          aria-pressed={selectedCategory === key}
          class={{ primary: selectedCategory === key }}
          onclick={() => (category = key)}
        >
          {categories[key]}
        </button>
      {/each}
    </div>
    {#if featuredPending}
      <p role="status" class="muted"><LoadingIndicator />Checking for published comments…</p>
    {:else if !ranked.length}
      <p role="status">No discussions qualified for this category.</p>
    {:else}
      {#if available.length}
        <ol class="discussion-list">
          {#each available as row (row.id)}
            <li>
              <button
                class="link"
                disabled={busy}
                onclick={() => open(featuredByDocument.get(row.id)!.id, true)}
              >
                {row.title}
              </button>
              {@render metadata(row)}
            </li>
          {/each}
        </ol>
      {:else}
        <p class="muted">No published snapshots for this category yet.</p>
      {/if}
      {#if awaitingSnapshot.length}
        <details>
          <summary>Other ranked discussions · No published snapshot</summary>
          <ol class="discussion-list">
            {#each awaitingSnapshot as row (row.id)}
              <li>
                <a href={row.url}>{row.title}</a>
                {@render metadata(row)}
              </li>
            {/each}
          </ol>
        </details>
      {/if}
    {/if}
  {/if}
</section>

<style>
  .discovery-section {
    margin-block: 1.5rem;
  }
  .featured-grid {
    display: grid;
    gap: 1rem;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr));
  }
  .discussion-list {
    padding-inline-start: 1.5rem;
  }
  .discussion-list li {
    padding-block: 0.65rem;
  }
  .discussion-list p {
    margin-block: 0.25rem;
  }
  .discussion-list button {
    text-align: left;
  }
</style>
