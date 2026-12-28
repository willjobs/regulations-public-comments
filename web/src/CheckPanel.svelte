<script lang="ts">
  import { requestsPerHour } from './check'
  import { onDestroy, tick, untrack } from 'svelte'
  import { adapter, type CheckQuestion } from './adapter'
  import { SvelteMap } from 'svelte/reactivity'
  import LoadingIndicator from './LoadingIndicator.svelte'
  import type { Collection, MirrorProgress, OfficialCheck } from './contracts'
  import type { RawRow } from './storage'

  let {
    collection,
    rows,
    progress,
    apiKey,
    running = $bindable(false),
    onconnect,
    onapply,
  }: {
    collection: Collection
    rows: () => ReadonlyMap<string, RawRow>
    progress: MirrorProgress
    /** A personal API key, or empty. */
    apiKey: string
    running?: boolean
    onconnect: () => void
    onapply: (rows: RawRow[], check: OfficialCheck) => Promise<void>
  } = $props()

  let message = $state('')
  let failure = $state('')
  let pending = $state.raw<{ question: CheckQuestion; answer: (choice: 'continue' | 'keep') => void }>()
  let controller: AbortController | undefined
  let stopped = false
  let panel: HTMLDivElement
  let checkButton = $state<HTMLButtonElement>()
  // Details already fetched, so that a retry does not request them again.
  const fetched = new SvelteMap<string, { modified: string | null; row: RawRow | null }>()

  let partial = $derived(progress.checked < progress.archived)

  const count = (value: number, one = 'comment') =>
    `${value.toLocaleString()} ${one}${value === 1 ? '' : 's'}`

  function ask(question: CheckQuestion, signal: AbortSignal) {
    return new Promise<'continue' | 'keep'>((resolve, reject) => {
      const abandon = () => reject(signal.reason)
      signal.addEventListener('abort', abandon, { once: true })
      message = ''
      pending = {
        question,
        answer: (choice) => {
          signal.removeEventListener('abort', abandon)
          pending = undefined
          resolve(choice)
        },
      }
      // Focus the choice that loses nothing.
      void tick().then(() => panel.querySelector<HTMLButtonElement>('[data-default]')?.focus())
    })
  }

  // Only removing withdrawn comments has no choice that keeps everything, apart from stopping.
  const canDefault = (question: CheckQuestion) =>
    question.kind === 'listing' || !question.many || question.removed > 0

  async function check() {
    if (running) return
    const run = new AbortController()
    controller = run
    running = true
    failure = ''
    try {
      const outcome = await adapter.checkOfficial(collection, rows(), {
        key: apiKey,
        progress,
        signal: run.signal,
        fetched,
        report: (text) => {
          if (controller === run) message = text
        },
        confirm: (question) => ask(question, run.signal),
      })
      if (controller !== run) return
      message = 'Saving checked comments'
      await onapply(outcome.rows, outcome.check)
      fetched.clear()
    } catch (error) {
      if (controller === run)
        failure = run.signal.aborted
          ? 'Check stopped. Your collection is unchanged.'
          : `Check failed. ${error instanceof Error ? error.message : 'Try again.'} Your collection is unchanged.`
    } finally {
      if (controller === run) {
        controller = undefined
        pending = undefined
        message = ''
        running = false
        // Return focus to the button that replaces "Stop check".
        if (stopped) void tick().then(() => checkButton?.focus())
        stopped = false
      }
    }
  }

  function stop() {
    stopped = true
    controller?.abort()
  }

  // A changed or removed key ends a check that is using it.
  let usedKey = untrack(() => apiKey)
  $effect(() => {
    if (apiKey === usedKey) return
    usedKey = apiKey
    untrack(() => controller?.abort())
  })

  onDestroy(() => {
    controller?.abort()
    controller = undefined
    running = false
  })
</script>

<div class="official-check" bind:this={panel}>
  {#if !apiKey}
    <button class="link" onclick={onconnect}>Connect an API key to check against Regulations.gov</button>
  {:else if running}
    {const question = $derived(pending?.question)}
    <p role="status">
      {#if question?.kind === 'listing'}
        Listing the comments on {count(question.documents, 'document')} takes about
        {count(question.requests, 'API request')}. A key allows about {requestsPerHour.toLocaleString()} an hour.{question.requests >
        requestsPerHour
          ? ' The check may stop at that limit, which leaves your collection unchanged.'
          : ''}
      {:else if question?.kind === 'changes'}
        {#if question.many}
          {#if question.removed}
            Loaded comments no longer listed by Regulations.gov: {question.removed.toLocaleString()}.
          {/if}
          {#if question.withdrawn}
            Loaded comments marked withdrawn: {question.withdrawn.toLocaleString()}.
          {/if}
          Removing them changes your collection.
        {/if}
        {#if question.requests}
          Fetching {count(question.requests)} takes {count(question.requests, 'API request')}. A key allows
          about {requestsPerHour.toLocaleString()} an hour{question.requests > requestsPerHour
            ? '. If the limit is reached, retry later to fetch the rest'
            : ''}.
        {/if}
      {:else}
        <LoadingIndicator />{message}
      {/if}
    </p>
    <div class="controls">
      {#if pending && question?.kind === 'listing'}
        <button class="primary" data-default onclick={() => pending?.answer('continue')}>
          List comments
        </button>
      {:else if pending && question?.kind === 'changes'}
        {const removals = $derived(question.removed + question.withdrawn)}
        {#if !question.many}
          <button class="primary" data-default onclick={() => pending?.answer('continue')}>
            Fetch {count(question.requests)}
          </button>
        {:else}
          {#if question.removed}
            <button class="primary" data-default onclick={() => pending?.answer('keep')}>
              {question.withdrawn ? 'Keep the unlisted ones' : 'Keep them'}{question.requests
                ? ` and fetch ${question.requests.toLocaleString()}`
                : ''}
            </button>
          {/if}
          <button onclick={() => pending?.answer('continue')}>
            Remove {count(removals)}{question.requests
              ? ` and fetch ${question.requests.toLocaleString()}`
              : ''}
          </button>
        {/if}
      {/if}
      <button data-default={question && !canDefault(question) ? true : undefined} onclick={stop}>
        Stop check
      </button>
    </div>
  {:else}
    <button bind:this={checkButton} onclick={() => void check()}>
      {failure ? 'Retry check' : 'Check against Regulations.gov'}
    </button>
    {#if partial}
      <p class="small muted">
        This is a random sample, so a new comment is added only if it falls in the part of the sample already
        read.
      </p>
    {/if}
  {/if}
  <p role="alert">{failure}</p>
</div>

<style>
  /* While idle it shares a line with the collection's other actions. */
  .official-check:has(> button) {
    display: inline-block;
    margin-right: 1rem;
    vertical-align: middle;
  }
  .official-check p:empty {
    margin: 0;
  }
</style>
