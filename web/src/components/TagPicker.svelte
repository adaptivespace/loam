<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { bind } from '../lib/keys';
  import { store } from '../lib/store.svelte';
  import { tagStore, type Tag } from '../lib/tagstore.svelte';
  import { cleanTag, tagKey } from '../lib/tags';

  // # or g: tag the selected goal(s). Type to find or create a tag; on an empty box, digits toggle pinned tags.
  let { ids }: { ids: string[] } = $props();
  let query = $state('');
  let cursor = $state(0);
  let input: HTMLInputElement | undefined = $state();
  let el: HTMLElement | undefined = $state();
  let pos = $state({ left: -9999, top: -9999 });

  const goals = $derived(ids.map((id) => store.goals[id]).filter(Boolean));
  const has = (t: { key: string }) => goals.filter((g) => g.tags.some((x) => tagKey(x) === t.key)).length;
  const fresh = $derived(cleanTag(query));
  const options = $derived.by(() => {
    const q = query.trim().replace(/^#/, '').toLowerCase();
    const pinned = tagStore.pinned.filter((t) => t.key.includes(q));
    const rest = tagStore.list.filter((t) => !t.pinned && t.key.includes(q)).slice(0, 12);
    const create = fresh && !tagStore.byKey(fresh) && !goals.some((g) => g.tags.some((x) => tagKey(x) === tagKey(fresh))) ? [{ key: tagKey(fresh), display: fresh, create: true }] : [];
    return [...create, ...pinned, ...rest] as (Pick<Tag, 'key' | 'display'> & { create?: boolean; pinned?: boolean })[];
  });

  const close = () => {
    board.tagging = null;
    void store.idle().then(() => tagStore.load()).catch(() => {}); // a new tag shows up in the list
  };

  function toggle(t: { key: string; display: string }) {
    const all = has(t) === goals.length;
    store.setTags(ids, (tags) => (all ? tags.filter((x) => tagKey(x) !== t.key) : tags.some((x) => tagKey(x) === t.key) ? tags : [...tags, t.display]));
    query = '';
  }

  function onKey(e: KeyboardEvent) {
    if (!query && /^[1-9]$/.test(e.key)) { // a tag can't start with a digit, so these are free on an empty box
      e.preventDefault();
      const t = tagStore.pinned[Number(e.key) - 1];
      if (t) toggle(t);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      cursor = Math.max(0, Math.min(options.length - 1, cursor + (e.key === 'ArrowDown' ? 1 : -1)));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (options[cursor]) toggle(options[cursor]);
      else if (!query) close();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
    }
  }

  $effect(() => {
    query;
    cursor = 0;
  });

  onMount(() => {
    void tagStore.load().catch(() => {});
    const row = document.querySelector(`[data-goal="${CSS.escape(ids[0])}"]`)?.getBoundingClientRect();
    const w = el!.offsetWidth, h = el!.offsetHeight;
    const top = row ? (row.bottom + h > innerHeight - 8 ? Math.max(8, row.top - h - 4) : row.bottom + 4) : innerHeight / 4;
    pos = { left: Math.min(Math.max(8, row ? row.left : (innerWidth - w) / 2), innerWidth - w - 8), top };
    input?.focus();
    return bind({ escape: close, tag: close }, { exclusive: true, priority: 3 });
  });
</script>

<svelte:window onpointerdown={(e) => !el?.contains(e.target as Node) && close()} />

<div class="picker" role="dialog" aria-label="Tags for {goals.length === 1 ? `“${goals[0].title}”` : `${goals.length} goals`}" bind:this={el}
  style:left="{pos.left}px" style:top="{pos.top}px">
  <input bind:this={input} bind:value={query} onkeydown={onKey} placeholder="Tag… (digits toggle pinned)" aria-label="Find or create a tag" />
  <ul role="listbox" aria-label="Tags">
    {#each options as t, i (t.key + (t.create ? '+' : ''))}
      {@const n = has(t)}
      <li role="option" aria-selected={n === goals.length && goals.length > 0} class:on={i === cursor}>
        <button tabindex="-1" onpointermove={() => (cursor = i)} onclick={() => toggle(t)}>
          <span class="mark" class:all={n === goals.length && n > 0} class:some={n > 0 && n < goals.length} aria-hidden="true"></span>
          {#if t.create}<span>Create <strong>#{t.display}</strong></span>
          {:else}
            <span class="badge" data-badge={tagStore.badgeOf(t.key)}>#{t.display}</span>
            {#if t.pinned}{@const k = tagStore.pinned.findIndex((p) => p.key === t.key) + 1}{#if k <= 9}<kbd>{k}</kbd>{/if}{/if}
          {/if}
        </button>
      </li>
    {:else}
      <li class="none">Type a name to create a tag</li>
    {/each}
  </ul>
</div>

<style>
  .picker { position: fixed; z-index: 56; width: 260px; padding: var(--s2); background: var(--raised); border: 1px solid var(--line); border-radius: 10px; box-shadow: var(--shadow); animation: appear 120ms var(--ease); }
  @keyframes appear { from { opacity: 0; translate: 0 -4px; } }
  input { width: 100%; height: 32px; padding: 0 var(--s2); border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); outline: none; }
  input:focus { border-color: var(--accent); }
  ul { list-style: none; margin: var(--s2) 0 0; padding: 0; max-height: 280px; overflow-y: auto; }
  li button { width: 100%; height: 30px; display: flex; align-items: center; gap: var(--s2); padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: var(--ink); text-align: left; }
  li.on button { background: var(--accent-soft); }
  .mark { flex: none; width: 14px; height: 14px; border: 1.5px solid var(--line-strong); border-radius: 4px; }
  .mark.all { background: var(--accent); border-color: var(--accent); }
  .mark.some { background: linear-gradient(var(--accent), var(--accent)) center / 8px 2px no-repeat; border-color: var(--accent); }
  .badge { flex: 1; display: inline-flex; align-items: center; gap: 6px; }
  .badge[data-badge]::before { content: ''; width: 7px; height: 7px; border-radius: 50%; background: var(--b); }
  kbd { padding: 1px 5px; min-width: 0; border-bottom-width: 1px; }
  .none { padding: var(--s2); color: var(--ink-3); font-size: var(--fs-sm); }
</style>
