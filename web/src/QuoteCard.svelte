<script lang="ts">
  import type { CommentRecord } from './contracts'
  import type { Quote } from './quotes'
  import CommentCard from './Record.svelte'

  let { quotes, records }: { quotes: Quote[]; records: Map<string, CommentRecord> } = $props()
  let position = $state(0)
  let openId = $state('')
  let current = $derived(quotes[position % quotes.length])
  let record = $derived(records.get(current.id))
</script>

<section class="panel quote-card" aria-labelledby="quote-heading">
  <h2 id="quote-heading">In commenters’ words</h2>
  <blockquote aria-live="polite">“{current.text}”</blockquote>
  <div class="controls">
    {#if record}
      <button
        class="link"
        aria-expanded={openId === current.id}
        onclick={() => (openId = openId === current.id ? '' : current.id)}
      >
        {openId === current.id ? 'Hide this comment' : 'Read this comment'}
      </button>
    {/if}
    {#if quotes.length > 1}
      <button onclick={() => (position = (position + 1) % quotes.length)}>Show another</button>
    {/if}
  </div>
  {#if record && openId === current.id}<CommentCard {record} expanded />{/if}
  <p class="small muted">
    Selected by rule from comments that mention personal experience. Not a summary of opinion.
  </p>
</section>

<style>
  .quote-card {
    grid-column: 1 / -1;
    overflow-wrap: anywhere;
  }
  blockquote {
    margin: 0 0 0.6rem;
    max-width: 62ch;
    font-family: var(--serif);
    font-size: clamp(1.15rem, 2vw, 1.4rem);
    line-height: 1.45;
  }
  p {
    margin: 0.5rem 0 0;
  }
</style>
