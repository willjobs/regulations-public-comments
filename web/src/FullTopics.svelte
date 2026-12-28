<script lang="ts">
  import { fullTopicColor, neutral } from './colors'
  import { tick } from 'svelte'
  import type { FullAnalysis } from './contracts'
  import { comments, fullCommentRecord, fullTopicLabels, share, unassignedLabel } from './full'
  import { exampleSentence } from './excerpt'
  import { percent, unassigned } from './selectors'
  import CommentCard from './Record.svelte'

  let {
    full,
    readable,
    distinct = $bindable(),
    open = $bindable(),
    read,
    context,
  }: {
    context: string[]
    full: FullAnalysis
    /** Loaded comments in each topic. */
    readable: Map<string, number>
    distinct: boolean
    open?: string
    read: (id: string) => void
  } = $props()

  let labels = $derived(fullTopicLabels(full))
  let rows = $derived([
    ...full.topics
      .map((topic) => ({
        ...topic,
        label: labels.get(topic.id)!,
        color: fullTopicColor(full, topic.id),
      }))
      .sort((a, b) => (distinct ? b.messages - a.messages : b.submissions - a.submissions)),
    {
      id: unassigned,
      label: unassignedLabel(full),
      color: neutral,
      ...full.unassigned,
      examples: undefined,
    },
  ])
  let total = $derived(distinct ? full.distinct : full.analyzed)

  async function toggle(id: string, row: HTMLElement) {
    const top = row.getBoundingClientRect().top
    open = open === id ? undefined : id
    await tick()
    window.scrollBy(0, row.getBoundingClientRect().top - top)
  }
</script>

<div class="section-head topic-head">
  <div>
    <h2 id="topic-list" tabindex="-1">Topics across all comments</h2>
    <p class="muted">
      Ranked by share of {total.toLocaleString()}
      {distinct ? 'distinct messages' : 'comments with text'}. Each message has one primary topic and may
      discuss several issues. Comments with nearly the same wording count as one distinct message.
      {#if rows.some((topic) => topic.label.startsWith('“'))}A name in quotation marks is a sentence that many
        of the topic’s comments share.{/if}
    </p>
  </div>
  <div class="count-switch" role="group" aria-label="Count by">
    <button aria-pressed={distinct} onclick={() => (distinct = true)}>Distinct messages</button>
    <button aria-pressed={!distinct} onclick={() => (distinct = false)}>Comments with text</button>
  </div>
</div>
{#if !full.topics.length}<p class="empty">No clear topics were identified in the available text.</p>{/if}
<div class="ranked">
  {#each rows as item (item.id)}
    {const count = $derived(distinct ? item.messages : item.submissions)}
    {const expanded = $derived(open === item.id)}
    <button
      class="rank-row"
      aria-expanded={expanded}
      disabled={!item.submissions}
      onclick={(event) => void toggle(item.id, event.currentTarget)}
    >
      <span>
        <i class="swatch" style:background={item.color}></i>{item.label}
        <small class="topic-counts">
          {comments(item.submissions)} · {item.messages.toLocaleString()}
          {item.messages === 1 ? 'distinct message' : 'distinct messages'}
        </small>
      </span>
      <strong>{share(count, total)}</strong>
      <span class="rank-track" aria-hidden="true">
        <i style:width={`${percent(count, total)}%`} style:background={item.color}></i>
      </span>
    </button>
    {const sentence = $derived(item.examples?.[0] && exampleSentence(item.examples[0].text, context))}
    {#if sentence}
      <p class="topic-excerpt">“{sentence}”</p>
    {/if}
    {#if expanded && item.submissions}
      <div class="topic-evidence panel">
        {#if readable.get(item.id)}
          <button class="primary" onclick={() => read(item.id)}>
            Read {readable.get(item.id)!.toLocaleString()}
            {readable.get(item.id) === 1 ? 'comment' : 'comments'} available on this topic
          </button>
        {:else}
          <p class="muted small">None of the comments you can read here are in this topic.</p>
        {/if}
        {#if item.examples?.length}
          <h3>Example comments</h3>
          {#each item.examples as example (example.id)}
            <CommentCard record={fullCommentRecord(example)} expanded />
          {/each}
        {/if}
      </div>
    {/if}
  {/each}
</div>
{#if full.attachmentOnly?.submissions}
  <p class="muted small">
    {comments(full.attachmentOnly.submissions)}
    {full.attachmentOnly.submissions === 1 ? 'is' : 'are'} only an attachment{full.attachmentText
      ? ' that could not be read,'
      : '. Attachment text is not analyzed,'}
    so {full.attachmentOnly.submissions === 1 ? 'it has' : 'they have'} no topic.
  </p>
{/if}

<style>
  .topic-excerpt {
    white-space: normal;
    overflow-wrap: anywhere;
  }
</style>
