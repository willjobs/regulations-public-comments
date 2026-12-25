<script lang="ts">
  import type { OfficialSummary } from './contracts'
  import { formatCommentText } from './comment-text'

  let { summary }: { summary: OfficialSummary } = $props()
  const kind = $derived(summary.url.startsWith('https://www.regulations.gov/docket/') ? 'docket' : 'document')
  const label = $derived(kind === 'docket' ? 'Docket summary' : 'Document summary')
</script>

<aside aria-label={label}>
  <p><strong>{label}</strong></p>
  <p>{formatCommentText(summary.text)}</p>
  <a href={summary.url}>Source {kind} on Regulations.gov</a>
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
</style>
