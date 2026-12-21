<script lang="ts">
  import { onMount } from 'svelte'
  import { categories, discussionMetric, loadDiscovery, loadFeatured } from './discovery'
  import type { Category, Discussion, Featured } from './discovery'

  let {
    open,
    select,
    openDiscussion,
    busy,
    showSyntheticExample = $bindable(false),
  }: {
    open: (id: string) => void
    select: (url: string) => void
    openDiscussion: (discussion: Discussion, snapshotId?: string) => void
    busy: boolean
    showSyntheticExample: boolean
  } = $props()
  let category = $state<Category>('active')
  let feed = $state<Awaited<ReturnType<typeof loadDiscovery>>>()
  let featured = $state<Featured[]>([])
  let status = $state('Loading discussions…')
  let featuredError = $state(false)
  let feedPending = $state(true)
  let featuredPending = $state(true)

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
        category =
          (Object.keys(categories) as Category[]).find((key) => loaded?.categories[key].length) ?? 'active'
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
          <div class="controls">
            <button class="primary" disabled={busy} onclick={() => open(item.id)}>Explore analysis</button>
            <button
              disabled={busy}
              onclick={() => select(`https://www.regulations.gov/document/${item.document}`)}
            >
              Get latest full dataset
            </button>
          </div>
        </article>
      {/each}
    </div>
  </section>
{/if}

<section class="discovery-section">
  <h2>Discover discussions</h2>
  {#if status}
    <p class="muted" role="status">{status}</p>
  {:else if feed}
    <p class="muted">
      {feed.candidateCount} observed documents · Seven-day window ending before {feed.endExclusive} UTC
      {#if Date.now() - Date.parse(feed.generatedAt) > 2 * 86400000}
        · Feed may be out of date{/if}
    </p>
    <div class="controls" role="group" aria-label="Discovery category">
      {#each Object.entries(categories) as [key, label] (key)}
        <button
          aria-pressed={category === key}
          class={{ primary: category === key }}
          onclick={() => (category = key as Category)}
        >
          {label}
        </button>
      {/each}
    </div>
    {#if !feed.categories[category].length}
      <p role="status">No discussions qualified for this category.</p>
    {:else}
      <ol class="discussion-list">
        {#each feed.categories[category] as row (row.id)}
          {const match = $derived(featured.find((item) => item.document === row.id))}
          <li>
            <button
              class="link"
              disabled={busy || featuredPending}
              onclick={() => openDiscussion(row, match?.id)}
            >
              {row.title}
            </button>
            <p class="small muted">{row.agency} · Document · {discussionMetric(category, row)}</p>
            {#if category === 'repeated' || category === 'diverse'}
              <p class="small muted">
                Full public document inventory · Analysis dated {(category === 'diverse'
                  ? (row.topicAnalyzedAt ?? row.analyzedAt)
                  : row.analyzedAt
                )?.slice(0, 10)}
              </p>
            {/if}
          </li>
        {/each}
      </ol>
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
