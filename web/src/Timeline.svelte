<script lang="ts">
  import { neutral, palette } from './colors'
  import { dateFilterLabel, formatDay } from './docket'
  import { busiest, legacyNote, postedNote, sampleKind } from './coverage'
  import { includesAttachmentText } from './contracts'
  import { tick } from 'svelte'
  import { timelineDefaults } from './navigation'
  import type { AnalysisClient, DailyCounts } from './analysis'
  import { SvelteMap } from 'svelte/reactivity'
  import type { CommentRecord, Dataset, Message } from './contracts'
  import { type Filter, percent, topicLabel, unassigned } from './selectors'

  let {
    records,
    dataset,
    index,
    apply,
    grouped,
    selectedDate,
    selectedCount,
    undoDate,
    analysis,
    compact = false,
    showComments,
    filtered = false,
    options = $bindable({ ...timelineDefaults }),
  }: {
    records: CommentRecord[]
    dataset: Dataset
    index: Map<string, Message>
    apply: (filter: Filter) => void
    grouped: boolean
    selectedDate?: Filter
    selectedCount?: number
    undoDate?: () => void
    analysis?: AnalysisClient
    compact?: boolean
    showComments?: () => void
    /** Whether filters other than a date range narrow the records. */
    filtered?: boolean
    options?: typeof timelineDefaults
  } = $props()

  const dayMs = 86_400_000
  const iso = (day: number) => new Date(day * dayMs).toISOString().slice(0, 10)
  const dateLabel = (day: number) => formatDay(iso(day), 'axis')
  const span = (start: number, end: number) =>
    formatDay(iso(start), 'short') + (start === end ? '' : ` to ${formatDay(iso(end), 'short')}`)
  let { field, width, share, breakdown } = $derived(options)
  let startDate = $state('')
  let endDate = $state('')
  $effect(() => {
    const [selectedField, start, end] = selectedDate?.value.split('/') ?? []
    startDate = selectedField === field ? start : ''
    endDate = selectedField === field ? end : ''
  })
  let sample = $derived(sampleKind(dataset))
  // An unfiltered random sample charts the exact published totals instead of its own records.
  let totals = $derived(
    sample === 'random-sample' && !filtered && field === 'posted' ? dataset.postedCounts : undefined,
  )
  let sampledCounts = $derived(sample === 'random-sample' && !totals)
  let dated = $derived<{ record?: CommentRecord; day: number; count: number }[]>(
    totals
      ? totals.map(([date, count]) => ({ day: Date.parse(date) / dayMs, count }))
      : records.flatMap((record) =>
          record[field] ? [{ record, day: Date.parse(record[field]!) / dayMs, count: 1 }] : [],
        ),
  )
  let range = $derived(
    dated.reduce(
      ([first, last], { day }) => [Math.min(day, first), Math.max(day, last)],
      [Infinity, -Infinity],
    ),
  )
  let chartWidth = $state(0)
  let days = $derived(range[1] - range[0] + 1)
  let interval = $derived(
    Math.max(
      width || (days <= 45 ? 1 : days <= 180 ? 7 : 30),
      Math.ceil(
        days / (width || chartWidth >= 500 || !chartWidth ? 366 : Math.max(22, Math.floor(chartWidth / 12))),
      ),
    ),
  )
  let groupLeaders = $derived.by(() => {
    const totals = new SvelteMap<string, number>()
    for (const record of records) {
      const message = index.get(record.id)
      if (message?.groupId) totals.set(message.representative, (totals.get(message.representative) ?? 0) + 1)
    }
    return [...totals]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([id]) => id)
  })
  let textLabel = $derived(includesAttachmentText(dataset) ? 'usable text' : 'inline text')
  let recordLegend = $derived([
    ...(breakdown === 'topic' && dataset.topics.length
      ? [
          ...dataset.topics.map((topic) => ({
            id: topic.id,
            label: topicLabel(dataset, topic.id),
            color: topic.color,
          })),
          { id: unassigned, label: 'No clear topic', color: neutral },
        ]
      : breakdown === 'group' && grouped
        ? [
            ...groupLeaders.map((id, i) => ({
              id,
              label: `Group represented by ${id}`,
              color: palette[i],
            })),
            { id: 'other', label: `Other ${textLabel}`, color: neutral },
          ]
        : [
            ...(grouped ? [{ id: 'repeat', label: 'Repeated-text group', color: palette[0] }] : []),
            {
              id: 'other',
              label: grouped
                ? 'Outside repeated-text groups'
                : textLabel[0].toUpperCase() + textLabel.slice(1),
              color: neutral,
            },
          ]),
    { id: 'missing', label: `No ${textLabel}`, color: '#d99a3d' },
  ])
  let legend = $derived(
    totals ? [{ id: 'published', label: 'Published comments', color: palette[0] }] : recordLegend,
  )
  let bins = $derived.by(() => {
    if (!dated.length) return []
    const result = Array.from({ length: Math.ceil(days / interval) }, (_, i) => {
      const start = range[0] + i * interval
      return {
        start,
        end: Math.min(start + interval - 1, range[1]),
        counts: new Map<string, number>(),
        total: 0,
      }
    })
    if (totals) {
      for (const { day, count } of dated) {
        const bin = result[Math.floor((day - range[0]) / interval)]
        bin.total += count
        bin.counts.set('published', (bin.counts.get('published') ?? 0) + count)
      }
      return result
    }
    if (pythonDays && breakdown === 'repeat') {
      for (const { key, counts } of pythonDays) {
        if (!key) continue
        const day = Date.parse(key) / dayMs
        const bin = result[Math.floor((day - range[0]) / interval)]
        if (!bin) continue
        bin.total += counts.submissions
        for (const [series, count] of [
          ['missing', counts.submissions - counts.text_eligible],
          ['repeat', grouped ? counts.repeated : 0],
          ['other', counts.text_eligible - (grouped ? counts.repeated : 0)],
        ] as const)
          bin.counts.set(series, (bin.counts.get(series) ?? 0) + count)
      }
      return result
    }
    for (const { record, day } of dated) {
      if (!record) continue
      const message = index.get(record.id)
      const group = message?.groupId ? message.representative : undefined
      let series = 'other'
      if (!record.text) series = 'missing'
      else if (breakdown === 'topic' && dataset.topics.length) series = message?.topic ?? unassigned
      else if (breakdown === 'group' && grouped)
        series = group && groupLeaders.includes(group) ? group : 'other'
      else if (group) series = 'repeat'
      const bin = result[Math.floor((day - range[0]) / interval)]
      bin.total++
      bin.counts.set(series, (bin.counts.get(series) ?? 0) + 1)
    }
    return result
  })
  let pythonDays = $state.raw<DailyCounts[]>()
  $effect(() => {
    const client = analysis
    const dateField = field
    const ids = records.length === dataset.records.length ? null : records.map((record) => record.id)
    const revision = dataset.provenance
    pythonDays = undefined
    if (!client || !revision || breakdown !== 'repeat') return
    let current = true
    void client
      .timeline(dateField, ids)
      .then((days) => {
        if (current) pythonDays = days
      })
      .catch(() => {})
    return () => {
      current = false
    }
  })
  let peak = $derived(
    bins.reduce<(typeof bins)[number] | undefined>(
      (best, bin) => (!best || bin.total > best.total ? bin : best),
      undefined,
    ),
  )
  let showShare = $derived(share && !totals)
  let axis = $derived(showShare ? 100 : Math.max(1, peak?.total ?? 0))
  // A sample's busiest day says little about the published peak, so samples claim none.
  let uniquePeak = $derived(
    !sampledCounts && peak && bins.filter((bin) => bin.total === peak?.total).length === 1 ? peak : undefined,
  )
  // The label sits in space above the plot, centred on its bar and kept inside the chart.
  let labelled = $derived(
    !showShare && uniquePeak && uniquePeak.total > 0 ? bins.indexOf(uniquePeak) : undefined,
  )
  let layerWidth = $state(0)
  let labelWidth = $state(0)
  let padding = $state(0)
  let labelLeft = $derived(
    labelled === undefined
      ? 0
      : Math.max(
          -padding,
          Math.min(
            layerWidth + padding - labelWidth,
            ((labelled + 0.5) * layerWidth) / bins.length - labelWidth / 2,
          ),
        ),
  )
  let shown = $derived(legend.filter((item) => bins.some((bin) => bin.counts.get(item.id))))
  let countNoun = $derived(totals ? 'published comment' : sampledCounts ? 'sampled comment' : 'comment')
  function overlapsSelection(start: number, end: number) {
    const [selectedField, from, to] = selectedDate?.value.split('/') ?? []
    return selectedField === field && iso(start) <= to && iso(end) >= from
  }

  let dateActions = $state<HTMLDivElement>()

  async function select(start: number, end: number) {
    apply({
      category: 'date',
      value: `${field}/${iso(start)}/${iso(end)}`,
      label: dateFilterLabel(field, iso(start), iso(end)),
    })
    await tick()
    dateActions?.focus()
  }
</script>

<section class={['timeline panel', { compact }]} aria-label="Comment activity">
  <div class="section-head">
    <div>
      <h2 id="activity-heading" tabindex="-1">
        {field === 'posted' ? 'When were comments posted?' : 'When were comments received?'}
      </h2>
    </div>
    {#if showComments && !selectedDate}<button class="link timeline-comments" onclick={showComments}>
        View comments →
      </button>{/if}
  </div>
  {#if sample === 'legacy-sample'}
    <p class="muted">{legacyNote}</p>
    {#if selectedDate}{@render dateSelection()}{/if}
  {:else}
    {@render chart()}
  {/if}
</section>

{#snippet dateSelection()}
  <div
    class="controls date-selection"
    bind:this={dateActions}
    tabindex="-1"
    role="group"
    aria-label="Selected date"
  >
    <strong>{selectedDate?.label}</strong>
    {#if sample !== 'complete' && selectedCount === 0}
      <span>No sampled comments from this selection.</span>
    {:else if showComments && selectedCount !== undefined}
      <button class="link" onclick={showComments}>
        View {selectedCount.toLocaleString()}{sample === 'complete' ? '' : ' sampled'}
        {selectedCount === 1 ? 'comment' : 'comments'}
      </button>
    {/if}
    {#if undoDate}<button class="link" onclick={undoDate}>Clear date</button>{/if}
  </div>
{/snippet}

{#snippet chart()}
  {#if bins.length}
    <div class="chart-plot" style:--headroom={labelled === undefined ? '0.6rem' : '2.75rem'}>
      <div class="chart-axis" aria-hidden="true">
        <span>{axis.toLocaleString()}{showShare ? '%' : ''}</span>
        <span>0</span>
      </div>
      <div class="chart-scroll" bind:clientWidth={chartWidth}>
        <div class={['bars-wrap', { 'fit-bars': !width }]}>
          {#if labelled !== undefined}
            {const bin = $derived(bins[labelled])}
            <div class="peak-layer" bind:clientWidth={layerWidth}>
              <button
                class="link bar-peak"
                style:left={`${labelLeft}px`}
                bind:offsetWidth={labelWidth}
                aria-label={`${busiest(interval)} · ${dateLabel(bin.start)}${bin.start === bin.end ? '' : `–${dateLabel(bin.end)}`} · ${bin.total.toLocaleString()} ${countNoun}${bin.total === 1 ? '' : 's'}`}
                onclick={() => select(bin.start, bin.end)}
              >
                <span>{busiest(interval)} ·</span>
                <span>
                  {dateLabel(bin.start)}{bin.start === bin.end ? '' : `–${dateLabel(bin.end)}`} ·
                  {bin.total.toLocaleString()}
                </span>
              </button>
            </div>
          {/if}
          <span class="bars-pad" bind:offsetWidth={padding} aria-hidden="true"></span>
          <div
            class={['bars', { 'fit-bars': !width }]}
            style:grid-template-columns={`repeat(${bins.length}, minmax(var(--bar-min, 24px), 1fr))`}
          >
            {#each bins as bin, i (bin.start)}
              {const label = $derived(
                `${span(bin.start, bin.end)}: ${bin.total} total; ${legend.map((item) => `${item.label}: ${bin.counts.get(item.id) ?? 0}`).join('; ')}`,
              )}
              <button
                class="bar"
                aria-pressed={overlapsSelection(bin.start, bin.end)}
                title={label}
                aria-label={label}
                onclick={() => select(bin.start, bin.end)}
              >
                {#each legend as item (item.id)}
                  {const count = $derived(bin.counts.get(item.id) ?? 0)}
                  <span
                    style:background={item.color}
                    style:height={`${showShare ? percent(count, bin.total) : (100 * count) / axis}%`}
                  ></span>
                {/each}
                {#if i === 0 || i === bins.length - 1 || (bins.length > 4 && bins.length - 1 - i >= Math.ceil(bins.length / 5) && i % Math.ceil(bins.length / 5) === 0)}
                  <small aria-hidden="true">{dateLabel(bin.start)}</small>
                {/if}
              </button>
            {/each}
          </div>
        </div>
      </div>
    </div>
    {#if selectedDate}{@render dateSelection()}{/if}
    {#if width && bins.length * 24 > chartWidth}
      <p class="small muted">Scroll to see all dates, {dateLabel(range[0])}–{dateLabel(range[1])}.</p>
    {/if}
    {#if shown.length > 1}
      <div class="legend">
        {#each shown as item (item.id)}<span><i style:background={item.color}></i>{item.label}</span>{/each}
      </div>
    {/if}
  {:else}
    <p class="empty">No {field} dates in this selection.</p>
  {/if}
  {#if !totals && records.length > dated.length}
    <p class="muted small">
      {records.length - dated.length}
      {records.length - dated.length === 1 ? 'comment has' : 'comments have'} no {field} date.
    </p>
  {/if}
  <details class="chart-options">
    <summary>Chart options</summary>
    <div class="controls">
      <label>
        Date
        <select aria-label="Date field" bind:value={options.field}>
          <option value="posted">Posted</option><option value="received">Received</option>
        </select>
      </label>
      <label>
        Bar width
        <select bind:value={options.width}>
          <option value={0}>Auto</option><option value={1}>One day</option><option value={7}>
            7 days
          </option><option value={30}>30 days</option>
        </select>
      </label>
      {#if !totals}
        <label>
          Split by
          <select bind:value={options.breakdown}>
            <option value="repeat">{grouped ? 'Repeated text' : 'Text availability'}</option>
            {#if grouped}<option value="group">Major groups</option>{/if}
            {#if dataset.topics.length}<option value="topic">Topics</option>{/if}
          </select>
        </label>
        <label>
          Scale
          <select bind:value={options.share}>
            <option value={false}>Count</option><option value={true}>Share</option>
          </select>
        </label>
      {/if}
    </div>
  </details>
  {#if !compact && bins.length}
    <form
      class="controls date-range"
      onsubmit={(event) => {
        event.preventDefault()
        if (startDate && endDate && startDate <= endDate)
          select(Date.parse(startDate) / dayMs, Date.parse(endDate) / dayMs)
      }}
    >
      <label>From <input type="date" bind:value={startDate} max={endDate || undefined} required /></label>
      <label>Through <input type="date" bind:value={endDate} min={startDate || undefined} required /></label>
      <button>Apply dates</button>
    </form>
  {/if}
  {#if selectedDate}<p class="muted small">The chart shows all dates within the other filters.</p>{/if}
  {#if field === 'posted'}<p class="muted small">{postedNote}</p>{/if}
  {#if sampledCounts}<p class="muted small">This chart counts sampled comments only.</p>{/if}
  {#if totals}<p class="muted small">
      The chart counts every published comment. Selecting a date shows the sampled comments from it.
    </p>{/if}
  {#if bins.length}
    <p class="muted small">
      {interval === 1 ? 'Each bar is one day' : `Each bar is ${interval} days`}{showShare
        ? '. Share of dated comments in each bar. Bars with no comments have no share.'
        : !uniquePeak && !sampledCounts
          ? `. ${busiest(interval)} (tied): ${axis.toLocaleString()} ${countNoun}${axis === 1 ? '' : 's'}.`
          : width && uniquePeak
            ? `. ${busiest(interval)}: ${span(uniquePeak.start, uniquePeak.end)}, ${uniquePeak.total.toLocaleString()} ${countNoun}${uniquePeak.total === 1 ? '' : 's'}.`
            : '.'}
    </p>
    <details>
      <summary>Activity counts by date</summary>
      <div class="chart-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Date</th>
              {#if !totals}<th scope="col">{sampledCounts ? 'Sampled total' : 'Total'}</th>{/if}
              {#each legend as item (item.id)}<th scope="col">{item.label}</th>{/each}
            </tr>
          </thead>
          <tbody>
            {#each bins as bin (bin.start)}
              <tr>
                <th scope="row">
                  <button class="link" onclick={() => select(bin.start, bin.end)}>
                    {formatDay(iso(bin.start), 'short')}{bin.start !== bin.end
                      ? ` – ${formatDay(iso(bin.end), 'short')}`
                      : ''}
                  </button>
                </th>
                {#if !totals}<td>{bin.total}</td>{/if}
                {#each legend as item (item.id)}
                  {const count = $derived(bin.counts.get(item.id) ?? 0)}
                  <td>{showShare ? (bin.total ? `${percent(count, bin.total)}%` : '—') : count}</td>
                {/each}
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </details>
    {#if dataset.deadline}<p class="small">
        Official comment deadline <time datetime={dataset.deadline}>
          {formatDay(dataset.deadline, 'short')}
        </time>
      </p>{/if}
  {/if}
{/snippet}
