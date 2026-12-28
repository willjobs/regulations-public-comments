<script lang="ts">
  import type { Dataset } from './contracts'
  import { commentPeriod, formatDay } from './docket'
  import { officialDocument } from './links'

  let { dataset, now = new Date() }: { dataset: Dataset; now?: Date } = $props()
  let id = $derived(dataset.source?.split('/').at(-1))
  // Regulations.gov document IDs begin with the agency's own code.
  let agency = $derived(id?.split(/[-_]/)[0])
  let status = $derived(dataset.officialStatus)
</script>

{#if agency}
  <ul class="docket-facts" aria-label="Docket facts">
    <li>{id}</li>
    <li>Agency: {agency}</li>
    {#if status?.commentEnd}<li>{commentPeriod(status.commentEnd, now)}</li>{/if}
    <li><a href={dataset.source}>View on Regulations.gov</a></li>
  </ul>
  {#if status?.laterRule}
    <p class="later-rule">
      A rule was posted in this docket on {formatDay(status.laterRule.posted)}:
      <a href={officialDocument(status.laterRule.id)}>{status.laterRule.title}</a>
    </p>
  {/if}
{/if}

<style>
  .docket-facts,
  .later-rule {
    margin: 0 0 0.3rem;
    color: var(--muted);
    font-size: 0.85rem;
    overflow-wrap: anywhere;
  }
  .docket-facts {
    display: flex;
    flex-wrap: wrap;
    gap: 0.1rem 1.1rem;
    list-style: none;
    padding: 0;
    font-variant-numeric: tabular-nums;
  }
  .docket-facts a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
    margin-block: -0.7rem;
  }
  .later-rule {
    display: -webkit-box;
    max-width: 120ch;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 1;
    line-clamp: 1;
    overflow: hidden;
  }
  /* The clipped link stays reachable, and shows in full while it has focus. */
  .later-rule:focus-within {
    display: block;
  }
  @media (max-width: 650px) {
    .later-rule {
      -webkit-line-clamp: 2;
      line-clamp: 2;
    }
  }
</style>
