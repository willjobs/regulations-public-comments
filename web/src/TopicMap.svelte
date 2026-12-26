<script lang="ts">
  import { neutral } from './colors'
  import type { CommentRecord, Dataset, Message } from './contracts'
  import { commentExcerpt, inMapArea, topicLabel, unassigned, type MapArea } from './selectors'

  let {
    dataset,
    points,
    representatives,
    selected,
    selectedTopic,
    inspect,
    selectTopics,
    viewComments,
    compact = false,
  }: {
    dataset: Dataset
    points: Message[]
    representatives: Map<string, CommentRecord>
    selected?: string
    selectedTopic?: string
    inspect?: (message: Message) => void
    selectTopics?: (topic: string) => void
    viewComments?: (bounds: MapArea) => void
    compact?: boolean
  } = $props()

  let canvas: HTMLCanvasElement
  let width = $state(600)
  let height = $state(320)
  let zoom = $state(1)
  let pan = $state({ x: 0, y: 0 })
  let mode = $state<'inspect' | 'pan' | 'area'>('inspect')
  let hovered = $state<Message>()
  let area = $state<{ x: number; y: number; endX: number; endY: number }>()
  let drag: { x: number; y: number; originalX: number; originalY: number } | undefined
  let selectedArea = $state<MapArea>()
  let listPage = $state(0)
  let listed = $derived(
    selectedArea ? points.filter((message) => inMapArea(message.point, selectedArea!)) : points,
  )
  let page = $derived(Math.min(listPage, Math.max(0, Math.ceil(listed.length / 10) - 1)))
  const position = (point: readonly [number, number]) => ({
    x: width / 2 + (point[0] - 0.5) * (width - 44) * zoom + pan.x,
    y: height / 2 + (point[1] - 0.5) * (height - 36) * zoom + pan.y,
  })

  $effect(() => {
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    const ratio = window.devicePixelRatio || 1
    canvas.width = width * ratio
    canvas.height = height * ratio
    ctx.scale(ratio, ratio)
    const colors = new Map(dataset.topics.map((topic) => [topic.id, topic.color]))
    const radius = points.length > 600 ? 2 : points.length > 100 ? 3.2 : 5
    for (const message of points) {
      if (!message.point) continue
      const { x, y } = position(message.point)
      const active =
        message.representative === selected ||
        message === hovered ||
        (selectedArea && inMapArea(message.point, selectedArea))
      ctx.beginPath()
      ctx.arc(x, y, active ? radius + 2 : radius, 0, 2 * Math.PI)
      ctx.fillStyle = colors.get(message.topic ?? unassigned) ?? neutral
      ctx.globalAlpha = selectedTopic && (message.topic ?? unassigned) !== selectedTopic ? 0.25 : 1
      ctx.fill()
      if (active) {
        ctx.strokeStyle = '#2a1029'
        ctx.lineWidth = 2
        ctx.stroke()
      }
    }
    ctx.globalAlpha = 1
    if (area) {
      ctx.strokeStyle = '#2a1029'
      ctx.strokeRect(area.x, area.y, area.endX - area.x, area.endY - area.y)
    }
  })

  function coordinates(event: PointerEvent) {
    const bounds = canvas.getBoundingClientRect()
    return { x: event.clientX - bounds.left, y: event.clientY - bounds.top }
  }
  let tapStart: { x: number; y: number } | undefined
  function nearest(x: number, y: number, radius = 15) {
    let closest: Message | undefined
    let best = radius ** 2
    for (const message of points) {
      const point = position(message.point!)
      const distance = (x - point.x) ** 2 + (y - point.y) ** 2
      if (distance < best) {
        best = distance
        closest = message
      }
    }
    return closest
  }

  function start(event: PointerEvent) {
    const { x, y } = coordinates(event)
    if (mode === 'inspect') {
      tapStart = { x, y }
      return
    }
    canvas.setPointerCapture(event.pointerId)
    if (mode === 'area') area = { x, y, endX: x, endY: y }
    else drag = { x, y, originalX: pan.x, originalY: pan.y }
  }
  function move(event: PointerEvent) {
    const { x, y } = coordinates(event)
    if (area) area = { ...area, endX: x, endY: y }
    else if (drag) pan = { x: drag.originalX + x - drag.x, y: drag.originalY + y - drag.y }
    else hovered = mode === 'inspect' ? nearest(x, y) : undefined
  }
  function end(event: PointerEvent) {
    if (tapStart) {
      const { x, y } = coordinates(event)
      if (Math.hypot(x - tapStart.x, y - tapStart.y) < 12) {
        const message = nearest(x, y, event.pointerType === 'touch' ? 22 : 15)
        if (message) inspect?.(message)
      }
      tapStart = undefined
    }
    if (area) {
      const { x, y } = area
      const { x: endX, y: endY } = coordinates(event)
      if (width > 44 && height > 36 && x !== endX && y !== endY) {
        const projectedX = (pixel: number) => (pixel - width / 2 - pan.x) / ((width - 44) * zoom) + 0.5
        const projectedY = (pixel: number) => (pixel - height / 2 - pan.y) / ((height - 36) * zoom) + 0.5
        selectedArea = [
          projectedX(Math.min(x, endX)),
          projectedY(Math.min(y, endY)),
          projectedX(Math.max(x, endX)),
          projectedY(Math.max(y, endY)),
        ]
      }
      listPage = 0
      area = undefined
    }
    drag = undefined
  }
</script>

<section aria-label="Topic map" class={{ compact }}>
  {#if !compact}
    <div class="section-head">
      <div>
        <h2>Text similarity</h2>
        <p class="muted">
          {points.length}
          {points.length === 1 ? 'distinct message' : 'distinct messages'} · {dataset.projection} projection
        </p>
      </div>
      <a
        href="#topic-list"
        onclick={(event) => {
          event.preventDefault()
          document.getElementById('topic-list')?.focus()
        }}
      >
        Jump to topic list
      </a>
    </div>
    <details
      class="map-tools"
      ontoggle={(event) => {
        if (!event.currentTarget.open) mode = 'inspect'
      }}
    >
      <summary>Map tools</summary>
      <div class="controls">
        <label>
          Pointer mode <select bind:value={mode}>
            <option value="inspect">Inspect</option><option value="pan">Pan</option><option value="area">
              Select area
            </option>
          </select>
        </label>
        <button aria-label="Zoom in" disabled={zoom >= 4} onclick={() => (zoom = Math.min(4, zoom * 1.35))}>
          +
        </button>
        <button aria-label="Zoom out" disabled={zoom <= 1} onclick={() => (zoom = Math.max(1, zoom / 1.35))}>
          −
        </button>
        <button
          onclick={() => {
            zoom = 1
            pan = { x: 0, y: 0 }
            selectedArea = undefined
            mode = 'inspect'
          }}
        >
          Reset map
        </button>
      </div>
    </details>
  {/if}
  <div class="map-frame" bind:clientWidth={width} bind:clientHeight={height}>
    <canvas
      bind:this={canvas}
      aria-hidden="true"
      onpointerdown={compact ? undefined : start}
      onpointermove={compact ? undefined : move}
      onpointerup={end}
      onpointercancel={() => {
        tapStart = undefined
        area = undefined
        drag = undefined
      }}
      onpointerleave={() => (hovered = undefined)}
      style:touch-action={mode === 'inspect' ? 'pan-y' : 'none'}
    ></canvas>
  </div>
  {#if !compact}
    <p class="map-preview muted" aria-live="polite">
      {hovered
        ? commentExcerpt(representatives.get(hovered.representative)?.text ?? hovered.representative)
        : 'Each point shows one comment. For repeated wording, it shows the group’s representative comment.'}
    </p>
    <p class="muted">
      Nearby points suggest approximate similarity in meaning. The map cannot show agreement or measure
      differences precisely.
    </p>
    {#if selectedArea}
      <div class="controls">
        <button class="primary" disabled={!listed.length} onclick={() => viewComments?.(selectedArea!)}>
          View selected comments
        </button>
        <button
          onclick={() => {
            selectedArea = undefined
            listPage = 0
          }}
        >
          Clear area selection ({listed.length})
        </button>
        {#if !listed.length}<span role="status">No points in this area.</span>{/if}
      </div>
    {/if}
    <details open={selectedArea !== undefined}>
      <summary>Map message list ({listed.length})</summary>
      <ul class="point-list">
        {#each listed.slice(page * 10, page * 10 + 10) as message (message.representative)}
          <li>
            <button
              class="link"
              aria-pressed={selected === message.representative}
              onclick={() => inspect?.(message)}
            >
              {commentExcerpt(
                representatives.get(message.representative)?.text ?? message.representative,
                90,
              )}
            </button>
            <button class="chip" onclick={() => selectTopics?.(message.topic ?? unassigned)}>
              Inspect topic · {topicLabel(dataset, message.topic ?? unassigned)}
            </button>
          </li>
        {/each}
      </ul>
      {#if listed.length > 10}
        <div class="controls">
          <button disabled={!page} onclick={() => (listPage = page - 1)}>Previous</button>
          <button disabled={(page + 1) * 10 >= listed.length} onclick={() => (listPage = page + 1)}>
            Next
          </button>
        </div>
      {/if}
    </details>
  {:else}
    <p class="small muted">{points.length.toLocaleString()} plotted messages</p>
  {/if}
</section>
