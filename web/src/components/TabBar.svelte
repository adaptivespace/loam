<script lang="ts">
  // Phones have no left bar: five fixed tabs along the bottom, the Inbox with its count and the four themes, each
  // opening on the page you used last there, as the left bar's do. A theme's pages are the tabs across its top, and
  // Search, Help and Settings sit at the top right (ThemeBar).
  import { waiting as inboxWaiting } from '../lib/inbox.svelte';
  import { hashOf } from '../lib/startpage.svelte';
  import { navThemes, openSection } from '../lib/navthemes.svelte';
  import { sectionOf, themeOf, THEMES } from '../mockups/pages';
  import Icon from './Icon.svelte';

  let { hash }: { hash: string } = $props();
  const section = $derived(sectionOf(hash));
  const theme = $derived(themeOf(section)?.id);
  const waiting = $derived(inboxWaiting()); // everything your Inbox holds
</script>

<nav class="tabbar" aria-label="Sections">
  <a href="#/inbox" class:on={section === 'inbox'} aria-current={section === 'inbox' ? 'page' : undefined}>
    <Icon name="inbox" size={20} /><span class="name">Inbox</span>
    {#if waiting}<span class="count">{waiting}<span class="sr-only"> waiting</span></span>{/if}
  </a>
  {#each THEMES as t (t.id)}
    {@const to = navThemes.page(t.id).id}
    <!-- The theme you're in is current (`true`); its tab across the top is the page (ThemeBar). -->
    <a href={hashOf(to)} class:on={theme === t.id} aria-current={theme === t.id ? 'true' : undefined} onclick={(e) => openSection(e, to)}>
      <Icon name={t.icon} size={20} /><span class="name">{t.label}</span>
    </a>
  {/each}
</nav>

<style>
  .tabbar { display: none; }
  @media (max-width: 760px) {
    .tabbar {
      position: fixed; left: 0; right: 0; bottom: 0; z-index: 30; height: var(--tabbar-h);
      display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
      /* --tabbar-h includes a gesture bar's inset: the links stay above it, and clear of a camera cutout in landscape */
      padding: 0 env(safe-area-inset-right, 0px) env(safe-area-inset-bottom, 0px) env(safe-area-inset-left, 0px);
      /* Opaque, no backdrop-filter: a blur over Daily's sandboxed frame is a compositing path we couldn't rule out
         on Android, and at 92% opacity it showed next to nothing. */
      border-top: 1px solid var(--line); background: var(--bg);
    }
    a {
      position: relative; min-width: 0; display: grid; place-items: center; align-content: center; gap: 2px; padding: 0 2px;
      color: var(--ink-3); text-decoration: none; font-size: var(--fs-xs); font-weight: 500;
    }
    .on { color: var(--accent); font-weight: 600; }
    /* Five cells of 72px at 360px hold "Explore" at 1.3× (a large system font); larger still, it's cut, never overlapped. */
    .name { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    /* Your Inbox's open entries, over the icon's corner: a count, never an alarm. */
    .count { position: absolute; top: 6px; left: calc(50% + 6px); min-width: 16px; height: 16px; padding: 0 4px; display: grid; place-items: center;
             border-radius: 8px; background: var(--accent); color: var(--accent-ink); font-size: 10px; font-weight: 700; }
  }
</style>
