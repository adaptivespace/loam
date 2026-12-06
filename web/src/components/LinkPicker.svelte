<script lang="ts">
  // "Link to goal": pick an existing goal for a calendar event. The day's goals come first; typing searches
  // every period.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { events } from '../lib/events.svelte';
  import { dateIn, HORIZON_NAMES, periodLabel } from '../lib/format';
  import { bind } from '../lib/keys';
  import { store, type Goal } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  let { eventId }: { eventId: number } = $props();
  const event = $derived(events.events[eventId]);
  let q = $state('');
  let found = $state<Goal[]>([]);
  let cursor = $state(0);
  let input: HTMLInputElement | undefined = $state();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let latest = 0;

  const day = $derived(event ? (event.all_day ? event.start : dateIn(event.start, board.tz)) : board.today());
  const nearby = $derived(store.inSlot('day', day).filter((g) => !g.done_date && !event?.goal_ids.includes(g.id)));
  const results = $derived(q.trim() ? found.filter((g) => !event?.goal_ids.includes(g.id)) : nearby);
  const close = () => (board.linking = null);

  $effect(() => {
    const text = q.trim();
    clearTimeout(timer);
    if (!text) return void (found = []);
    timer = setTimeout(async () => {
      const ticket = ++latest;
      try {
        const got = (await api.get<{ goals: Goal[] }>(`/goals?${new URLSearchParams({ q: text, open: 'true', limit: '20' })}`)).goals;
        if (ticket === latest) { found = got; cursor = 0; }
      } catch {
        toast('Search failed', { tone: 'error' });
      }
    }, 120);
  });

  async function pick(g: Goal | undefined) {
    if (!g || !event) return;
    close();
    store.adopt(g);
    await events.link(event.id, g.id);
    toast(`Linked to “${g.title}”`);
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      cursor = Math.max(0, Math.min(results.length - 1, cursor + (e.key === 'ArrowDown' ? 1 : -1)));
    } else if (e.key === 'Enter') { e.preventDefault(); void pick(results[cursor]); }
    else if (e.key === 'Escape') { e.preventDefault(); close(); }
  }

  onMount(() => {
    input?.focus();
    return bind({ escape: close }, { exclusive: true, priority: 3 });
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && close()}>
  <div class="palette" role="dialog" aria-modal="true" aria-label="Link to a goal">
    <div class="field">
      <Icon name="link" size={18} />
      <input bind:this={input} bind:value={q} onkeydown={onKey} placeholder="Link “{event?.title}” to…" aria-label="Find a goal to link" />
    </div>
    <ul role="listbox" aria-label="Goals">
      {#each results as g, i (g.id)}
        <li role="option" aria-selected={i === cursor} class:on={i === cursor}>
          <button tabindex="-1" onpointermove={() => (cursor = i)} onclick={() => pick(g)}>
            <span class="t">{g.title}</span>
            <span class="where">{g.horizon ? `${HORIZON_NAMES[g.horizon]} · ${periodLabel(g.horizon, g.period_start)}` : `in “${g.parent?.title ?? 'a goal'}”`}</span>
          </button>
        </li>
      {/each}
    </ul>
    {#if !results.length}<p class="none">{q.trim() ? `Nothing matches “${q.trim()}”.` : `No open goals on ${periodLabel('day', day)} · type to search every period`}</p>{/if}
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 66; background: var(--scrim); display: grid; place-items: start center; padding: 14vh var(--s4) 0; }
  .palette { width: min(100%, 520px); background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); overflow: hidden; animation: pop 140ms var(--ease); }
  @keyframes pop { from { opacity: 0; translate: 0 -6px; } }
  .field { display: flex; align-items: center; gap: var(--s3); padding: 0 var(--s4); height: 52px; border-bottom: 1px solid var(--line); color: var(--ink-3); }
  input { flex: 1; min-width: 0; border: 0; outline: none; background: none; font-size: var(--fs-lg); color: var(--ink); }
  ul { list-style: none; margin: 0; padding: var(--s1); max-height: 50vh; overflow-y: auto; }
  ul:empty { display: none; }
  li button { width: 100%; display: flex; align-items: baseline; justify-content: space-between; gap: var(--s3); padding: var(--s2) var(--s3); border: 0; border-radius: 6px; background: none; text-align: left; color: var(--ink); }
  li.on button { background: var(--accent-soft); }
  .t { min-width: 0; overflow-wrap: anywhere; }
  .where { flex: none; font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; }
  .none { margin: 0; padding: var(--s3) var(--s4); color: var(--ink-3); font-size: var(--fs-sm); }
</style>
