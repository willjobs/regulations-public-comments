<script lang="ts">
  import { tick } from 'svelte'
  import type { CommentRecord, FullAnalysis, FullGroup, Message } from './contracts'
  import { formatCommentText } from './comment-text'
  import { comments, dateRange, fullCommentRecord, share } from './full'
  import { distinctExcerpts } from './excerpt'
  import { percent } from './selectors'
  import CommentCard from './Record.svelte'
  import Variations from './Variations.svelte'

  let {
    full,
    records,
    messages,
    open = $bindable(),
    page = $bindable(0),
    filterGroup,
    context,
  }: {
    context: string[]
    full: FullAnalysis
    records: Map<string, CommentRecord>
    messages: Message[]
    open?: string
    page?: number
    filterGroup: (message: Message) => void
  } = $props()
  const pageSize = 10

  type Row = Omit<FullGroup, 'count'> & { count?: number }
  let sampleGroups = $derived(
    new Map(messages.flatMap((message) => (message.groupId ? [[message.groupId, message]] : []))),
  )
  // A link or the map can name a group that is not among the largest listed.
  let other = $derived.by(() => {
    if (!open || full.groups.some((group) => group.id === open)) return
    const message = sampleGroups.get(open)
    return message ? { id: open, shown: message.members, message } : undefined
  })
  let rows = $derived<Row[]>(
    other
      ? [
          ...full.groups,
          {
            id: other.id,
            shown: other.shown,
            representative: records.get(other.message.representative)?.text
              ? fullCommentRecord({
                  id: other.message.representative,
                  text: records.get(other.message.representative)!.text!,
                })
              : undefined,
          } as Row,
        ]
      : full.groups,
  )

  let quotes = $derived(
    distinctExcerpts(
      rows.map((group) => group.representative?.text),
      context,
    ),
  )

  function members(group: Row) {
    return (group.shown ?? sampleGroups.get(group.id)?.members ?? []).flatMap((id) => records.get(id) ?? [])
  }

  async function toggle(id: string) {
    open = open === id ? undefined : id
    page = 0
    await tick()
    if (open) document.getElementById('group-evidence')?.focus()
  }
</script>

<p class="muted">
  {comments(full.repeated)} of {full.analyzed.toLocaleString()} with text closely match at least one other comment,
  in {full.groupCount.toLocaleString()}
  {full.groupCount === 1 ? 'group' : 'groups'}.
  {#if full.groups.length < full.groupCount}The {full.groups.length} largest are listed.{/if}
  Counts and shares cover every comment. Similar wording alone cannot show coordination or intent.
</p>
{#if !full.groups.length}<p class="empty">No groups of closely matching wording were found.</p>{/if}
<div class="ranked">
  {#each rows as group, position (group.id)}
    {const expanded = $derived(open === group.id)}
    <button class="rank-row" aria-expanded={expanded} onclick={() => void toggle(group.id)}>
      <span>
        {#if group.representative}{quotes[position]}{:else}Group with no example text{/if}
        {#if group.count}<small class="group-dates">{dateRange(group.firstPosted, group.lastPosted)}</small>
        {:else}<small class="group-dates">Smaller group, not among the largest</small>{/if}
      </span>
      {#if group.count}
        <strong>{comments(group.count)} · {share(group.count, full.analyzed)}</strong>
        <span class="rank-track" aria-hidden="true">
          <i style:width={`${percent(group.count, full.analyzed)}%`}></i>
        </span>
      {/if}
    </button>
    {#if expanded}
      {const readable = $derived(members(group))}
      {const current = $derived(Math.min(page, Math.max(0, Math.ceil(readable.length / pageSize) - 1)))}
      {const example = $derived(group.representative)}
      {const message = $derived(sampleGroups.get(group.id))}
      <div class="group-evidence panel">
        <h3 id="group-evidence" tabindex="-1">
          {!example
            ? 'No example text'
            : 'sharedWording' in example
              ? 'Wording these comments share'
              : 'Representative comment'}
        </h3>
        {#if example && 'sharedWording' in example}
          <p class="original">{formatCommentText(example.text)}</p>
          <p class="muted small">
            Many comments in this group use this wording. It is not quoted from any one comment.
          </p>
        {:else if example}
          <CommentCard record={records.get(example.id) ?? fullCommentRecord(example)} expanded />
        {/if}
        {#if readable.length}
          <h3>Comments you can read from this group ({readable.length.toLocaleString()})</h3>
          <Variations
            members={readable}
            representative={example && 'id' in example ? example.id : undefined}
            note="Compares only the comments you can read here, not the whole group."
          />
          {#if message}
            <button onclick={() => filterGroup(message)}>Filter to these comments</button>
          {/if}
          {#each readable.slice(current * pageSize, (current + 1) * pageSize) as record (record.id)}
            <div class="group-member"><CommentCard {record} /></div>
          {/each}
          {#if readable.length > pageSize}
            <div class="controls pager">
              <button disabled={!current} onclick={() => (page = current - 1)}>Previous</button>
              <span>Page {current + 1}</span>
              <button
                disabled={(current + 1) * pageSize >= readable.length}
                onclick={() => (page = current + 1)}
              >
                Next
              </button>
            </div>
          {/if}
        {:else}
          <p class="empty">None of the comments you can read here belong to this group.</p>
        {/if}
      </div>
    {/if}
  {/each}
</div>

<style>
  .group-dates {
    display: block;
    color: var(--muted);
  }
  .group-evidence {
    overflow-wrap: anywhere;
  }
  /* Exact counts are wide, so they sit under the wording on a phone. */
  @media (max-width: 650px) {
    button.rank-row {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
