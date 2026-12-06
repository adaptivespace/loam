<script lang="ts">
  // The left bar (docs/UI.md rules 1–5): an 84 px rail, each entry its icon above its name. The Inbox with its
  // count, then the four themes, Plan, Read, Explore and Do, each opening on the page you used last there (its pages are
  // the tabs across its top, ThemeBar). At the bottom, below a line: Search (the palette, as Ctrl K), Settings with its
  // live badges, Help (the shortcuts, as `?`, on every page). A phone has its tab bar instead.
  import { board } from '../lib/board.svelte';
  import { gateway } from '../lib/gateway.svelte';
  import { settingsHref } from '../lib/settings';
  import { hashOf, startPage } from '../lib/startpage.svelte';
  import { waiting as inboxWaiting } from '../lib/inbox.svelte';
  import { navThemes, openSection } from '../lib/navthemes.svelte';
  import { sectionOf, themeOf, THEMES } from '../mockups/pages';
  import Icon from './Icon.svelte';
  import SettingsBadges from './SettingsBadges.svelte';
  import Wordmark from './Wordmark.svelte';

  let { hash }: { hash: string } = $props();
  const onSettings = $derived(hash.startsWith('#/settings'));
  const section = $derived(sectionOf(hash));
  const theme = $derived(themeOf(section)?.id);

  // The logo goes to your start page (Settings → Appearance), as a link to it does elsewhere. The left bar is
  // never a phone's, so with none chosen that's Horizons.
  const home = $derived(startPage.section(false));
  const waiting = $derived(inboxWaiting()); // everything your Inbox holds
</script>

<nav class="sidebar" aria-label="Main">
  <a class="brand" href={hashOf(home.id)} title="Start page: {home.label}" onclick={(e) => openSection(e, home.id)}><Wordmark compact /></a>
  <ul>
    <li>
      <a class="item" class:active={section === 'inbox'} aria-current={section === 'inbox' ? 'page' : undefined} href="#/inbox">
        <Icon name="inbox" size={20} /><span class="name">Inbox</span>
        {#if waiting}<span class="count">{waiting}<span class="sr-only"> waiting</span></span>{/if}
      </a>
    </li>
    {#each THEMES as t (t.id)}
      {@const to = navThemes.page(t.id).id}
      <!-- The theme you're in is current (`true`); its tab is the page (ThemeBar). -->
      <li>
        <a class="item" class:active={theme === t.id} aria-current={theme === t.id ? 'true' : undefined} href={hashOf(to)} onclick={(e) => openSection(e, to)}>
          <Icon name={t.icon} size={20} /><span class="name">{t.label}</span>
        </a>
      </li>
    {/each}
  </ul>
  <ul class="bottom">
    <li>
      <button class="item" title="Search everything (Ctrl K)" aria-haspopup="dialog" onclick={() => (board.searching = true)}>
        <Icon name="search" size={20} /><span class="name">Search</span>
      </button>
    </li>
    <li>
      <a class="item" class:active={onSettings} href={settingsHref(gateway.stopped)} aria-current={onSettings ? 'page' : undefined}>
        <Icon name="settings" size={20} /><span class="name">Settings</span>
        <span class="badges"><SettingsBadges compact /></span>
      </a>
    </li>
    <li>
      <button class="item" title="Help and keyboard shortcuts (?)" aria-haspopup="dialog" onclick={() => (board.help = true)}>
        <Icon name="help" size={20} /><span class="name">Help</span>
      </button>
    </li>
  </ul>
</nav>

<style>
  /* The rail (rule 1): 84 px, as the owner's mockup, wide enough for "Explore" and "Settings" under their icons. */
  .sidebar { flex: none; width: 84px; display: flex; flex-direction: column; padding: 12px 8px; border-right: 1px solid var(--line); background: var(--bg); overflow: hidden; }
  .brand { height: 32px; display: flex; align-items: center; justify-content: center; margin-bottom: 10px; border-radius: var(--radius); color: var(--ink); text-decoration: none; }
  .brand:hover { background: var(--hover); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; }
  .bottom { margin-top: auto; padding-top: var(--s2); border-top: 1px solid var(--line); }
  .item {
    position: relative; width: 100%; display: grid; justify-items: center; gap: 3px; padding: 8px 2px;
    border: 0; border-radius: 10px; background: none; color: var(--ink-2); text-decoration: none;
    font: inherit; font-size: var(--fs-xs); font-weight: 500; white-space: nowrap;
  }
  .name { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
  .item:hover { background: var(--hover); color: var(--ink); }
  .item.active { background: var(--selected); color: var(--ink); font-weight: 650; }
  /* Rule 4's badges, and your Inbox's open entries, over the icon's corner: a count, never an alarm. */
  .item .badges { position: absolute; top: 3px; left: calc(50% + 4px); display: flex; overflow: visible; }
  .count { position: absolute; top: 3px; left: calc(50% + 4px); min-width: 16px; height: 16px; padding: 0 4px; display: grid; place-items: center;
           border-radius: 8px; background: var(--accent); color: var(--accent-ink); font-size: 10px; font-weight: 700; }
  @media (max-width: 760px) { .sidebar { display: none; } }
</style>
