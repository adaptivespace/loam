<script lang="ts">
  // Above a page (docs/UI.md rule 7): its theme's name and its pages as tabs, the one you're on marked. A theme
  // opens on the page you used last there (lib/navthemes). On a phone the bar also holds what the left bar's bottom does,
  // as icons at the top right: Search, Help and Settings with its badges; on a page in no theme (the Inbox, Settings) the
  // logo and those icons alone. A page with settings of its own (the Daily briefing, the Reader, the Desk) has a ⋯
  // at the bar's right end, before those icons on a phone: its settings, in place of the page (lib/pagesettings).
  import { board } from '../lib/board.svelte';
  import { gateway } from '../lib/gateway.svelte';
  import { integrations } from '../lib/integrations.svelte';
  import { settingsHref } from '../lib/settings';
  import { hashOf, startPage } from '../lib/startpage.svelte';
  import { openSection } from '../lib/navthemes.svelte';
  import { hasSettings, PAGE_SETTINGS, pageSettingsHref, pageSettingsOf } from '../lib/pagesettings';
  import { pagesOf, sectionOf, themeOf } from '../mockups/pages';
  import Icon from './Icon.svelte';
  import SettingsBadges from './SettingsBadges.svelte';
  import Wordmark from './Wordmark.svelte';

  let { hash }: { hash: string } = $props();
  const section = $derived(sectionOf(hash));
  const theme = $derived(themeOf(section));
  const onSettings = $derived(hash.startsWith('#/settings'));
  const home = $derived(startPage.section(true)); // the logo shows only on a phone
  const own = $derived(hasSettings(section) ? section : null); // the page whose settings the ⋯ opens
  const onOwn = $derived(!!own && pageSettingsOf(hash) === own);
</script>

<header class="themebar" class:bare={!theme}>
  {#if theme}
    <p class="label name">{theme.label}</p>
    <nav class="tabs" aria-label={theme.label}>
      {#each pagesOf(theme.id) as s (s.id)}
        <a href={hashOf(s.id)} class:on={section === s.id} aria-current={section === s.id ? 'page' : undefined} onclick={(e) => openSection(e, s.id)}>{s.label}</a>
      {/each}
    </nav>
  {:else}
    <a class="brand" href={hashOf(home.id)} title="Start page: {home.label}" onclick={(e) => openSection(e, home.id)}><Wordmark /></a>
  {/if}
  {#if own}
    <a class="more" class:on={onOwn} href={pageSettingsHref(own)} aria-label="{PAGE_SETTINGS[own]} settings" title="{PAGE_SETTINGS[own]} settings"
       aria-current={onOwn ? 'page' : undefined}><Icon name="more" size={20} /></a>
  {/if}
  <div class="tools">
    <button class="tool" aria-label="Search" title="Search everything" aria-haspopup="dialog" onclick={() => (board.searching = true)}><Icon name="search" size={20} /></button>
    <button class="tool" aria-label="Help" title="Help and keyboard shortcuts" aria-haspopup="dialog" onclick={() => (board.help = true)}><Icon name="help" size={20} /></button>
    <a class="tool settings" class:on={onSettings} href={settingsHref(gateway.stopped)} aria-label="Settings" title="Settings"
       aria-current={onSettings ? 'page' : undefined}><Icon name="settings" size={20} /><SettingsBadges compact /></a>
  </div>
</header>

<style>
  /* A desktop: one row, the name then the tabs, a line below; only in a theme. The tools are the left bar's there. */
  .themebar { flex: none; display: flex; align-items: center; gap: var(--s4); height: 48px; padding: 0 var(--s6); border-bottom: 1px solid var(--line); background: var(--bg); }
  .themebar.bare, .tools { display: none; }
  .name { margin: 0; }
  .tabs { display: flex; gap: 2px; align-self: stretch; min-width: 0; overflow-x: auto; scrollbar-width: none; }
  .tabs a { display: flex; align-items: center; padding: 0 var(--s3); border-bottom: 2px solid transparent; color: var(--ink-2); text-decoration: none; white-space: nowrap; }
  .tabs a:hover { color: var(--ink); }
  .tabs a.on { color: var(--ink); font-weight: 600; border-bottom-color: var(--accent); }
  .more { flex: none; margin-left: auto; width: 36px; height: 36px; display: grid; place-items: center; border-radius: var(--radius); color: var(--ink-3); }
  .more:hover, .more.on { color: var(--ink); background: var(--hover); }
  .brand { display: flex; align-items: center; height: 36px; color: var(--ink); text-decoration: none; }

  /* A phone: the name (or the logo) and the tools on the first row, the tabs below across the width. */
  @media (max-width: 760px) {
    .themebar, .themebar.bare { display: grid; grid-template-columns: minmax(0, 1fr) auto; height: auto; gap: 0; padding: 4px 4px 0 var(--s4); }
    .themebar.bare { padding-bottom: 4px; }
    .themebar:has(.more) { grid-template-columns: minmax(0, 1fr) auto auto; }
    .tools { display: flex; gap: 2px; grid-row: 1; grid-column: -2; }
    .more { grid-row: 1; grid-column: 2; margin: 0; width: 44px; height: 44px; }
    .tabs { grid-row: 2; grid-column: 1 / -1; height: 40px; margin-left: calc(-1 * var(--s3)); }
    .tool { position: relative; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: var(--radius); background: none; color: var(--ink-3); }
    .tool:hover, .tool.on { color: var(--ink); }
    .tool :global(.badges) { position: absolute; top: 6px; left: 24px; }
  }
</style>
