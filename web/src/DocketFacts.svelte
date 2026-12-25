<script lang="ts">
  import type { Dataset } from './contracts'
  import { commentPeriod, formatDay } from './docket'
  import { officialDocument } from './links'

  let { dataset, now = new Date() }: { dataset: Dataset; now?: Date } = $props()
  // Regulations.gov document IDs begin with the agency's own code.
  let agency = $derived(dataset.source?.split('/').at(-1)?.split('-')[0])
  let status = $derived(dataset.officialStatus)
</script>

{#if agency}
  <ul class="docket-facts" aria-label="Docket facts">
    <li>Agency: {agency}</li>
    {#if status?.commentEnd}<li>{commentPeriod(status.commentEnd, now)}</li>{/if}
    {#if status?.laterRule}
      <li>
        A rule was posted in this docket on {formatDay(status.laterRule.posted)}:
        <a href={officialDocument(status.laterRule.id)}>{status.laterRule.title}</a>
      </li>
    {/if}
  </ul>
{/if}

<style>
  .docket-facts {
    display: flex;
    flex-wrap: wrap;
    gap: 0.15rem 1.25rem;
    list-style: none;
    margin: 0 0 0.35rem;
    padding: 0;
    font-size: 0.88rem;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
</style>
