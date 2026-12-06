<script lang="ts">
  // loam's mark (Horizons: four soil horizons, the thin top one over fuller ones below) and its wordmark, Inter
  // Display SemiBold outlined, so no font loads for it. The paths are docs/brand's; the layers' colours are the
  // --loam-horizon-* tokens, so they follow the theme. Compact is the mark alone, as the left bar shows it;
  // either way it reads as one image named loam.
  let { compact = false }: { compact?: boolean } = $props();
</script>

<span class="wordmark" role="img" aria-label="loam"
  ><svg class="mark" viewBox="6 6 88 88" aria-hidden="true"
    ><path class="h1" d="M 20 20 C 35 15.5 45 17 54 20 C 63 23 72 19.5 80 19" stroke-width="6.3" /><path
      class="h2" d="M 17 39 C 34 32 45 35 54 39 C 65 43 74 40 83 38" stroke-width="11.5" /><path
      class="h3" d="M 15 59 C 31 52.5 44 56 55 60 C 68 64 77 60 85 59" stroke-width="13.5" /><path
      class="h4" d="M 14.8 80 C 30 75.7 42 78.3 53 81 C 65 83.8 76 80.2 85.2 80" stroke-width="14.7" /></svg
  >{#if !compact}<svg class="word" viewBox="0 0 282 104" aria-hidden="true"
      ><path d="M22.532 6H6.933V98.231H22.532Z" /><path
        d="M65.064 99.717C84.315 99.717 97.314 85.913 97.314 65.61C97.314 45.306 84.315 31.379 65.064 31.379C45.813 31.379 32.814 45.306 32.814 65.61C32.814 85.913 45.813 99.717 65.064 99.717ZM65.064 86.656C54.974 86.656 48.599 78.671 48.599 65.61C48.599 52.487 55.036 44.44 65.064 44.44C75.03 44.44 81.468 52.549 81.468 65.61C81.468 78.609 75.092 86.656 65.064 86.656Z" /><path
        d="M127.466 99.283C138.113 99.283 143.622 94.826 146.717 89.008H146.965V98.231H162.316V53.663C162.316 40.045 152.226 31.565 135.204 31.565C118.119 31.565 107.473 40.169 106.73 53.168H121.771C122.205 47.659 127.281 43.697 134.894 43.697C142.384 43.697 146.841 47.659 146.841 53.23V53.725C146.841 58.182 142.694 58.367 130.561 59.729C117.067 61.153 104.873 64.805 104.873 79.661C104.873 92.722 114.467 99.283 127.466 99.283ZM131.304 87.708C124.495 87.708 120.1 84.675 120.1 79.537C120.1 73.595 125.795 71.181 132.48 70.19C138.918 69.2 144.984 68.209 146.903 66.971V74.028C146.903 81.642 141.518 87.708 131.304 87.708Z" /><path
        d="M175.57 98.231H191.168V59.234C191.168 49.887 197.173 44.811 204.229 44.811C211.162 44.811 216.114 49.454 216.114 56.572V98.231H231.28V58.12C231.28 50.32 236.17 44.811 244.093 44.811C250.778 44.811 256.225 48.649 256.225 57.315V98.231H271.886V55.087C271.886 39.735 262.353 31.565 249.974 31.565C240.441 31.565 232.642 36.393 229.175 43.945C226.452 36.455 219.209 31.565 210.357 31.565C202.125 31.565 194.635 35.774 190.673 44.192V32.865H175.57Z" /></svg
    >{/if}</span
>

<style>
  .wordmark { display: inline-flex; align-items: center; gap: 7px; }
  .mark { width: 20px; height: 20px; flex: none; }
  .mark path { fill: none; stroke-linecap: round; stroke-linejoin: round; }
  .h1 { stroke: var(--loam-horizon-1); }
  .h2 { stroke: var(--loam-horizon-2); }
  .h3 { stroke: var(--loam-horizon-3); }
  .h4 { stroke: var(--loam-horizon-4); }
  /* The wordmark's l is 92 of its 104 units: 14px tall sets it beside the old 15px label. */
  .word { height: 14px; width: auto; aspect-ratio: 282 / 104; fill: currentColor; }
</style>
