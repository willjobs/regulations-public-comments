<script lang="ts">
  const pages = [1, 2, 3]
</script>

<span class="loading-indicator" aria-hidden="true">
  {#each pages as page (page)}<span></span>{/each}
</span>

<style>
  .loading-indicator {
    display: inline-flex;
    align-items: flex-end;
    gap: 0.12em;
    height: 1.15em;
    margin-inline-end: 0.45em;
    vertical-align: -0.06em;
    white-space: nowrap;
    color: inherit;
  }

  .loading-indicator > span {
    position: relative;
    width: 0.43em;
    height: 0.67em;
    border: 1px solid;
    border-radius: 0.09em;
    transform: rotate(-8deg);
    opacity: 0.72;
    animation: lift-page 1.65s ease-in-out infinite;
  }

  .loading-indicator > span::after {
    position: absolute;
    inset: 28% 22% auto;
    height: 1px;
    background: currentColor;
    box-shadow: 0 0.13em currentColor;
    content: '';
  }

  .loading-indicator > span:nth-child(2) {
    animation-delay: 0.15s;
  }

  .loading-indicator > span:nth-child(3) {
    animation-delay: 0.3s;
  }

  @keyframes lift-page {
    0%,
    58%,
    100% {
      transform: rotate(-8deg);
      opacity: 0.72;
    }
    25% {
      transform: translateY(-0.3em) rotate(10deg);
      opacity: 1;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .loading-indicator > span {
      animation: none;
    }
  }
</style>
