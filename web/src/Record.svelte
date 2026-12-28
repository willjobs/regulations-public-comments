<script lang="ts">
  import { getContext, tick } from 'svelte'
  import type { CommentRecord } from './contracts'
  import { formatDay } from './docket'
  import { formatCommentText } from './comment-text'
  import Highlight from './Highlight.svelte'
  import { matchRanges } from './highlight'
  import { clip } from './selectors'

  let {
    record,
    expanded = false,
    query = '',
    evidence,
    highlightQuery = '',
  }: {
    record: CommentRecord
    expanded?: boolean
    query?: string
    evidence?: string
    /** Text to mark, set only for exact search. */
    highlightQuery?: string
  } = $props()
  const hideParent = getContext<((parent: string) => boolean) | undefined>('hideParent')
  let formatted = $derived(record.text ? formatCommentText(record.text) : undefined)
  let snippet = $derived.by(() => {
    if (evidence) return formatCommentText(evidence)
    const text = formatted ?? 'Inline text unavailable.'
    const position = query ? (matchRanges(text, query)[0]?.[0] ?? -1) : -1
    const start = position > 80 ? position - 52 : 0
    // Blank lines would use up the few lines a snippet shows.
    const rest = text.slice(start).replace(/\n\s*\n/g, '\n')
    return (start ? '…' : '') + clip(rest, Math.max(420, query.length + 55))
  })
  // Short comments are shown whole, with their paragraphs.
  let full = $derived(
    expanded || !formatted || formatted === snippet || (!evidence && formatted.length <= 420),
  )
  let open = $state(false)
  let copyStatus = $state('')
  let manualCopy = $state('')
  let manualField = $state<HTMLTextAreaElement>()

  function citation() {
    const shown = full || open ? formatted : snippet
    const posted = record.posted ? `, posted ${record.posted}` : ''
    const source = record.source ? `\n${record.source}` : ''
    return `“${shown}”\nPublic comment ${record.id}${posted}${source}`
  }

  async function copyQuote() {
    const text = citation()
    manualCopy = ''
    try {
      await navigator.clipboard.writeText(text)
      copyStatus = 'Quote copied.'
    } catch {
      manualCopy = text
      copyStatus = 'Select and copy this quote.'
      await tick()
      manualField?.focus()
      manualField?.select()
    }
  }
</script>

<article class="record">
  {#if full}
    <p class="original">
      <Highlight text={formatted ?? 'Inline text unavailable.'} query={formatted ? highlightQuery : ''} />
    </p>
  {:else}
    <p class={['original', { snippet: !evidence }]}>
      <Highlight text={snippet} query={highlightQuery} />
    </p>
    <details bind:open>
      <summary>Read full comment</summary>
      <p class="original"><Highlight text={formatted!} query={highlightQuery} /></p>
    </details>
  {/if}
  <div class="record-meta">
    <strong>{formatCommentText(record.title || record.id)}</strong>
    {#if record.title && record.title !== record.id}<span>{record.id}</span>{/if}
    {#if record.posted}<span>
        Posted <time datetime={record.posted}>{formatDay(record.posted, 'short')}</time>
      </span>{/if}
    {#if record.received}<span>
        Received <time datetime={record.received}>{formatDay(record.received, 'short')}</time>
      </span>{/if}
    {#if record.parent}{#if !hideParent?.(record.parent)}<span>Document {record.parent}</span>{/if}
    {:else if record.parentObject}<span>Parent object {record.parentObject}</span>{/if}
    {#if record.submitter}<span>{record.submitter}</span>{/if}
    {#if record.organization}<span>{record.organization}</span>{/if}
    {#if record.withdrawn}<span>Marked withdrawn by Regulations.gov</span>{/if}
    {#if record.attachmentCount}<span>
        {record.attachmentCount}
        {record.attachmentCount === 1 ? 'attachment' : 'attachments'}
      </span>{/if}
    {#if record.source}<a href={record.source}>Official comment</a>{/if}
    {#each record.attachmentLinks as link, index (link)}
      <a href={link}>Attachment file {index + 1}</a>
    {/each}
    {#if record.text}
      <button class="link" onclick={() => void copyQuote()}>Copy quote with citation</button>
    {/if}
    <span role="status">{copyStatus}</span>
  </div>
  {#if manualCopy}
    <textarea
      class="manual-copy"
      aria-label="Quote with citation"
      readonly
      rows="4"
      bind:this={manualField}
      value={manualCopy}></textarea>
  {/if}
</article>
