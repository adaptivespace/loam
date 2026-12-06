<script lang="ts">
  // Settings → Appearance (as in the design's option C): how loam looks, and its clock. Light or dark (System
  // follows the device; lib/theme) and the start page (lib/startpage) are kept in this browser; the timezone
  // (Timezone.svelte) is loam's own, for every device. Each part says where it counts. The start page is the Inbox or a
  // page of a theme, grouped by theme, or Default: the Calendar on a phone, else Horizons. The phone's tabs are fixed
  // (the Inbox and the four themes), so this page doesn't show them.
  import { MediaQuery } from 'svelte/reactivity';
  import { pagesOf, SECTIONS, THEMES } from '../mockups/pages';
  import { PHONE } from '../lib/navthemes.svelte';
  import { startPage, fallback } from '../lib/startpage.svelte';
  import { setTheme, theme, type ThemePref } from '../lib/theme.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import Timezone from './Timezone.svelte';

  /** Light or dark: the colours, not the navigation's themes. */
  const COLOURS: [ThemePref, string][] = [['system', 'System'], ['light', 'Light'], ['dark', 'Dark']];
  const alone = SECTIONS.filter((s) => !s.theme); // the Inbox, in no theme
  // The start page: none chosen is Default, named for what it is here; AUTO is its value, as '' is Horizons' id.
  const AUTO = 'auto';
  const phone = new MediaQuery(PHONE);
  const fallbackLabel = $derived(fallback(phone.current).label);
  const start = $derived(startPage.chosen?.id ?? AUTO);
</script>

<section aria-labelledby="appearance-h">
  <SettingsHead id="appearance-h" title="Appearance" lead="How loam looks, and its clock." />

  <section class="part" aria-labelledby="theme-h">
    <div class="h"><h2 id="theme-h">Theme</h2><span class="scope">This device</span></div>
    <p class="sub">System follows your device.</p>
    <div class="seg" role="radiogroup" aria-labelledby="theme-h">
      {#each COLOURS as [value, name] (value)}
        <button role="radio" aria-checked={theme.pref === value} class:on={theme.pref === value} onclick={() => setTheme(value)}>{name}</button>
      {/each}
    </div>
  </section>

  <section class="part" aria-labelledby="start-h">
    <div class="h"><h2 id="start-h">Start page</h2><span class="scope">This device</span></div>
    <p class="sub" id="start-sub">Where loam opens, and where its logo takes you.</p>
    <select class="input start" aria-labelledby="start-h" aria-describedby="start-sub" value={start} onchange={(e) => (e.currentTarget.value === AUTO ? startPage.reset() : startPage.choose(e.currentTarget.value))}>
      <option value={AUTO}>Default ({fallbackLabel})</option>
      {#each alone as s (s.id)}<option value={s.id}>{s.label}</option>{/each}
      {#each THEMES as t (t.id)}
        <optgroup label={t.label}>{#each pagesOf(t.id) as s (s.id)}<option value={s.id}>{s.label}</option>{/each}</optgroup>
      {/each}
    </select>
    <p class="hint">A theme opens on the page you used last there.</p>
  </section>

  <section class="part" aria-labelledby="timezone-h">
    <div class="h"><h2 id="timezone-h">Timezone</h2><span class="scope">Every device</span></div>
    <p class="sub">loam’s clock: what “today” is, a task’s time, and when the daily briefing and the nightly jobs run.</p>
    <Timezone labelledby="timezone-h" />
  </section>
</section>

<style>
  .part { display: grid; justify-items: start; margin-bottom: var(--s6); }
  .h { display: flex; align-items: baseline; gap: var(--s2); flex-wrap: wrap; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .scope { font-size: var(--fs-xs); color: var(--ink-3); }
  .sub { margin: var(--s1) 0 var(--s3); max-width: 64ch; font-size: var(--fs-sm); color: var(--ink-2); }
  .hint { margin: var(--s2) 0 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .seg { display: inline-grid; grid-template-columns: repeat(3, minmax(88px, 1fr)); gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg button { border: 0; background: none; height: 32px; border-radius: 6px; font-size: var(--fs-sm); color: var(--ink-2); }
  .seg button.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .start { width: 100%; max-width: 280px; }
</style>
