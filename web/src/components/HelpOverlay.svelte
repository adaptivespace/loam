<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { bind, HELP as groups } from '../lib/keys';

  // A modal: it takes the focus while open, and gives it back on closing to what had it (the left bar's Help button),
  // if that's still on the page.
  let sheet = $state<HTMLElement>();
  onMount(() => {
    const before = document.activeElement as HTMLElement | null;
    sheet?.focus();
    const unbind = bind({ escape: () => (board.help = false), help: () => (board.help = false) }, { exclusive: true });
    return () => {
      unbind();
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && (board.help = false)}>
  <!-- Nothing in it takes the focus: Tab stays on the sheet, as a modal must. -->
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="help-title" tabindex="-1" bind:this={sheet}
       onkeydown={(e) => { if (e.key === 'Tab') e.preventDefault(); }}>
    <header>
      <h2 id="help-title">Keyboard shortcuts</h2>
      <p class="muted">Inactive while typing, except <kbd>Esc</kbd> <kbd>Enter</kbd> <kbd>Tab</kbd></p>
    </header>
    <div class="groups">
      {#each groups as g}
        <section>
          <h3 class="label">{g.name}</h3>
          <dl>
            {#each g.rows as row}
              <dt>
                {#if row.chord}<kbd>{row.chord}</kbd><span class="then">then</span>{/if}
                {#each row.keys.filter((k) => k !== row.chord) as k, i}{#if i}<span class="or">/</span>{/if}<kbd>{k}</kbd>{/each}
              </dt>
              <dd>{row.label}</dd>
            {/each}
          </dl>
        </section>
      {/each}
    </div>
  </div>
</div>

<style>
  /* One key column for every group (--keys-w), so the descriptions start at one x in each, and line up across a row of
     groups. staff-engineer: a fixed width, not each group's max-content. 128 px holds the widest row, Del / Backspace:
     about 115 px in SF Mono at 11 px, 102 px in headless Chromium's mono. The ceiling: a longer key row wraps its chips
     inside the column; capture.spec fails first (no wrap, 15% headroom, at 1440 px). On a phone (<= 480 px) the column
     is 92 px, and Del / Backspace wraps there, to leave the descriptions room. */
  .scrim { position: fixed; inset: 0; z-index: 70; background: var(--scrim); display: grid; place-items: center; padding: var(--s4); }
  .sheet:focus { outline: none; }
  .sheet { --keys-w: 128px; width: min(100%, 1120px); max-height: 100%; overflow: auto; background: var(--raised); border-radius: 12px;
    box-shadow: var(--shadow); padding: var(--s5) var(--s6) var(--s6); }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s2) var(--s4); flex-wrap: wrap; margin-bottom: var(--s5); }
  h2 { margin: 0; font-size: var(--fs-lg); }
  header p { margin: 0; font-size: var(--fs-xs); }
  .groups { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); gap: var(--s5) var(--s6); }
  h3 { margin: 0 0 var(--s3); }
  dl { margin: 0; display: grid; grid-template-columns: var(--keys-w) minmax(0, 1fr); gap: var(--s2) var(--s3); align-items: baseline; }
  dt { display: flex; flex-wrap: wrap; align-items: baseline; gap: 3px; }
  dd { margin: 0; color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.4; }
  .or, .then { color: var(--ink-3); font-size: var(--fs-xs); }
  .then { padding: 0 2px; }
  @media (max-width: 480px) {
    .sheet { --keys-w: 92px; padding: var(--s4); }
  }
</style>
