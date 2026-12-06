<script lang="ts">
  // Settings → Tags: the pinned tags, in the filter's order (keys 1–9), each with its badge color; pin another by name.
  import { onMount } from 'svelte';
  import { BADGES, tagStore } from '../lib/tagstore.svelte';
  import { cleanTag } from '../lib/tags';
  import { toast } from '../lib/toasts.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let pinName = $state('');
  const unpinned = $derived(tagStore.list.filter((t) => !t.pinned && t.count > 0));
  onMount(() => void tagStore.load().catch(() => toast('Couldn’t load tags', { tone: 'error' })));

  async function pin(e: SubmitEvent) {
    e.preventDefault();
    const name = cleanTag(pinName);
    if (!name) return void toast('A tag starts with a letter, then letters, digits, _ or -', { tone: 'error' });
    await tagStore.pinByName(name);
    pinName = '';
  }
</script>

<section aria-labelledby="tags-h">
  <SettingsHead id="tags-h" title="Tags" lead="Pinned tags get a chip in the filter, in this order: keys 1–9." />
  <ul class="pinned" aria-label="Pinned tags">
    {#each tagStore.pinned as t, i (t.id)}
      <li>
        <span class="name" data-badge={t.badge}>#{t.display}</span>
        <span class="count">{t.count} goal{t.count === 1 ? '' : 's'}</span>
        <span class="swatches" role="radiogroup" aria-label="Badge for #{t.display}">
          {#each BADGES as b}
            <button class="swatch" data-badge={b} role="radio" aria-checked={t.badge === b} aria-label={b} title={b} onclick={() => tagStore.patch(t.id, { badge: b })}></button>
          {/each}
        </span>
        <span class="order">
          <button class="btn quiet small" aria-label="Move #{t.display} up" disabled={i === 0} onclick={() => tagStore.shift(t.id, -1)}>↑</button>
          <button class="btn quiet small" aria-label="Move #{t.display} down" disabled={i === tagStore.pinned.length - 1} onclick={() => tagStore.shift(t.id, 1)}>↓</button>
          <button class="btn quiet small" onclick={() => tagStore.patch(t.id, { pinned: false })}>Unpin</button>
        </span>
      </li>
    {:else}
      <li class="empty">Nothing pinned yet.</li>
    {/each}
  </ul>
  <form class="pin" onsubmit={pin}>
    <input class="input" bind:value={pinName} placeholder="Pin a tag, e.g. health" aria-label="Tag to pin" list="tag-names" />
    <datalist id="tag-names">{#each unpinned as t (t.id)}<option value={t.display}></option>{/each}</datalist>
    <button class="btn">Pin</button>
  </form>
  <details class="how">
    <summary>How this works</summary>
    <p>Every tag shows on its goals in its color; pinning adds the filter chip and its key. Badge colors are never the six goal colors.</p>
  </details>
</section>

<style>
  .pinned { list-style: none; margin: 0 0 var(--s4); padding: 0; border-top: 1px solid var(--line); }
  .pinned li { display: flex; align-items: center; gap: var(--s2) var(--s3); min-height: 48px; padding: var(--s1) 0; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
  .name { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; min-width: 120px; }
  .name::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--b); }
  .count { font-size: var(--fs-xs); color: var(--ink-3); }
  .swatches { display: inline-flex; gap: 6px; margin-left: auto; }
  .swatch { width: 18px; height: 18px; padding: 0; border: 0; border-radius: 50%; background: var(--b); }
  .swatch[aria-checked='true'] { box-shadow: 0 0 0 2px var(--bg), 0 0 0 3.5px var(--b); }
  .order { display: inline-flex; gap: 2px; }
  .btn.small { height: 28px; padding: 0 var(--s2); }
  .empty { color: var(--ink-3); font-size: var(--fs-sm); }
  .pin { display: flex; gap: var(--s2); margin-bottom: var(--s5); }
  .pin .input { flex: 1; min-width: 0; max-width: 280px; }
  /* A phone: the tag and its count, then its colors and order. */
  @media (max-width: 480px) {
    .pinned li { display: grid; grid-template-columns: minmax(0, 1fr) auto; padding: var(--s2) 0; }
    .count { text-align: right; }
    .swatches { margin-left: 0; }
  }
</style>
