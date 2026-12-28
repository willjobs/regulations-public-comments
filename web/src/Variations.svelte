<script lang="ts">
  import type { CommentRecord } from './contracts'
  import { compareWording, maxVariationMembers } from './variations'

  let {
    members,
    representative,
    note,
  }: { members: CommentRecord[]; representative?: string; note?: string } = $props()
  let result = $derived(compareWording(members, representative))
</script>

{#if result.compared > 1}
  <section class="variations" aria-label="Wording differences">
    <h3>How the wording varies</h3>
    {#if note}<p class="small muted">{note}</p>{/if}
    <p>
      {result.identical > 1
        ? `${result.identical.toLocaleString()} of ${result.compared.toLocaleString()} submissions are word-for-word identical.`
        : `No two of these ${result.compared.toLocaleString()} submissions are word-for-word identical.`}
    </p>
    {#if result.capped}
      <p class="small muted">Only the first {maxVariationMembers} submissions were compared.</p>
    {/if}
    {#if result.differences.length}
      <p class="small muted">Differences from the most common wording:</p>
      <ul>
        {#each result.differences as item, i (i)}
          <li>
            {#if item.added}<p><strong>Added:</strong> <ins>{item.added}</ins></p>{/if}
            {#if item.removed}<p><strong>Removed:</strong> <del>{item.removed}</del></p>{/if}
            {#if item.count > 1}<p class="small muted">{item.count.toLocaleString()} submissions</p>{/if}
          </li>
        {/each}
      </ul>
    {/if}
    {#if result.hidden}
      <p class="small muted">
        {result.hidden === 1
          ? '1 comment has a different name, place or closing, which is not shown.'
          : `${result.hidden.toLocaleString()} comments have a different name, place or closing, which are not shown.`}
      </p>
    {/if}
  </section>
{/if}

<style>
  .variations {
    overflow-wrap: anywhere;
  }
  li {
    margin-bottom: 0.5rem;
  }
  li p {
    margin: 0;
  }
  ins {
    text-decoration-thickness: 1px;
  }
</style>
