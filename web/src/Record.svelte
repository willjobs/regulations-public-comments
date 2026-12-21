<script lang="ts">
  import type { CommentRecord } from './contracts'
  import { formatCommentText } from './comment-text'
  import { clip } from './selectors'

  let {
    record,
    expanded = false,
    query = '',
    evidence,
  }: { record: CommentRecord; expanded?: boolean; query?: string; evidence?: string } = $props()
  let formatted = $derived(record.text ? formatCommentText(record.text) : undefined)
  let snippet = $derived.by(() => {
    if (evidence) return formatCommentText(evidence)
    const text = formatted ?? 'Inline text unavailable.'
    const position = query ? text.toLocaleLowerCase().indexOf(query.toLocaleLowerCase()) : -1
    const start = position > 80 ? position - 52 : 0
    return (start ? '…' : '') + clip(text.slice(start), Math.max(190, query.length + 55))
  })
</script>

<article class="record">
  <div class="record-meta">
    <strong>{formatCommentText(record.title || record.id)}</strong>
    {#if record.title && record.title !== record.id}<span>{record.id}</span>{/if}
    {#if record.posted}<span>Posted <time datetime={record.posted}>{record.posted}</time></span>{/if}
    {#if record.received}<span>Received <time datetime={record.received}>{record.received}</time></span>{/if}
    {#if record.parent}<span>Document {record.parent}</span>
    {:else if record.parentObject}<span>Parent object {record.parentObject}</span>{/if}
    {#if record.submitter}<span>{record.submitter}</span>{/if}
    {#if record.organization}<span>{record.organization}</span>{/if}
    {#if record.withdrawn}<span>Marked withdrawn by Regulations.gov</span>{/if}
  </div>
  {#if expanded || !formatted || formatted === snippet}
    <p class="original">{formatted ?? 'Inline text unavailable.'}</p>
  {:else}
    <p class="original">{snippet}</p>
    <details>
      <summary>Read full comment</summary>
      <p class="original">{formatted}</p>
    </details>
  {/if}
  <div class="record-meta">
    {#if record.attachmentCount !== undefined}<span>
        {record.attachmentCount}
        {record.attachmentCount === 1 ? 'attachment' : 'attachments'}
      </span>{/if}
    {#if record.source}<a href={record.source}>Official comment</a>{/if}
    {#each record.attachmentLinks as link, index (link)}
      <a href={link}>Attachment file {index + 1}</a>
    {/each}
  </div>
</article>
