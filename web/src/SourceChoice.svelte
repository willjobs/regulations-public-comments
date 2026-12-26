<script lang="ts">
  /** Choose between the keyless archive and the official API. */
  let { value = $bindable(), disabled = false }: { value: 'mirror' | 'api'; disabled?: boolean } = $props()
  const name = $props.id()
  const sources = [
    { id: 'mirror', title: 'Mirrulations archive', note: 'Public copy, no key needed' },
    { id: 'api', title: 'Regulations.gov', note: 'Official source, needs your API key' },
  ] as const
</script>

<fieldset class="source-choice" {disabled}>
  <legend>Load comments from</legend>
  {#each sources as source (source.id)}
    <label>
      <input type="radio" {name} value={source.id} bind:group={value} />
      <span><strong>{source.title}</strong><small>{source.note}</small></span>
    </label>
  {/each}
</fieldset>

<style>
  .source-choice {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    min-width: 0;
    margin: 0 0 0.75rem;
    padding: 0;
    border: 0;
  }
  legend {
    margin-bottom: 0.4rem;
    padding: 0;
    font-weight: 600;
  }
  label {
    display: flex;
    flex: 1 1 15rem;
    align-items: center;
    gap: 0.6rem;
    max-width: 24rem;
    padding: 0.6rem 0.8rem;
    border: 1px solid var(--control);
    border-radius: 0.45rem;
    cursor: pointer;
  }
  label:has(:checked) {
    border-color: var(--accent);
    background: var(--tint);
    box-shadow: inset 0 0 0 1px var(--accent);
  }
  label:has(:focus-visible) {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  input {
    flex: none;
    width: 1.1rem;
    min-height: 0;
    height: 1.1rem;
    margin: 0;
    accent-color: var(--accent);
  }
  span {
    display: grid;
  }
  small {
    color: var(--muted);
    font-weight: 400;
  }
</style>
