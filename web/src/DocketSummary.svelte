<script lang="ts">
  import type { OfficialSummary } from './contracts'
  import { formatCommentText } from './comment-text'

  let { summary, clamp = false }: { summary: OfficialSummary; clamp?: boolean } = $props()
  const kind = $derived(summary.url.startsWith('https://www.regulations.gov/docket/') ? 'docket' : 'document')
  const label = $derived(kind === 'docket' ? 'Docket summary' : 'Document summary')
  let open = $state(false)
  let overflows = $state(false)

  // Measured while clamped, so the button appears only when text is actually hidden.
  function measure(node: HTMLElement) {
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (!open) overflows = node.scrollHeight > node.clientHeight + 1
    })
    observer.observe(node)
    return () => observer.disconnect()
  }
</script>

<aside class={{ clamp }} aria-label={label}>
  {#if !clamp}<p><strong>{label}</strong></p>{/if}
  <p class={['text', { clamped: clamp && !open }]} {@attach clamp ? measure : undefined}>
    {formatCommentText(summary.text)}
  </p>
  {#if !clamp || open || !overflows}
    <a href={summary.url}>Source {kind} on Regulations.gov</a>
  {/if}
  {#if clamp && (open || overflows)}
    <button class="link" aria-expanded={open} onclick={() => (open = !open)}>
      {open ? 'Show less' : 'Read more'}
    </button>
  {/if}
</aside>

<style>
  aside {
    max-width: 74ch;
    margin-block: 0.85rem;
    padding: 0.75rem 0.9rem;
    border-inline-start: 3px solid var(--accent);
    background: var(--panel);
    overflow-wrap: anywhere;
  }
  p {
    margin-bottom: 0.35rem;
  }
  a {
    font-size: 0.875rem;
  }
  aside.clamp {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    column-gap: 1rem;
    max-width: 92ch;
    margin-block: 0.4rem;
    padding: 0;
    border: 0;
    background: none;
    color: var(--muted);
    font-size: 0.92rem;
  }
  .clamp .text {
    flex-basis: 100%;
    margin: 0;
  }
  .clamped {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
  }
  /* Same type as the text, centered on its last line, so that their baselines meet. */
  .clamp button {
    min-height: 44px;
    margin-block: calc((1.55em - 44px) / 2);
    font-size: inherit;
  }
</style>
