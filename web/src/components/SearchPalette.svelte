<script lang="ts">
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import type { CalEvent } from '../lib/events.svelte';
  import { HORIZON_NAMES, dateIn, dayLabel, periodLabel, timeIn } from '../lib/format';
  import { bind } from '../lib/keys';
  import { openFound, revealGoal } from '../lib/reveal';
  import { store, type Goal } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  // Ctrl/Cmd+K: search everything, grouped by kind. Enter opens a goal (or a comment's goal) in its column,
  // highlighted, an event's details, and anything else at its link. `snippet`: plain, matched, plain, … (loam/search.py).
  type Hit = { kind: string; id: string; title: string; snippet: string[]; goal?: Goal; event?: CalEvent; link?: string; archived?: boolean };
  type Group = { kind: string; hits: Hit[] };
  const NAMES: Record<string, string> = {
    goal: 'Goals', comment: 'Comments', event: 'Events', contact: 'Contacts', message: 'Messages', article: 'Articles', highlight: 'Highlights',
    conversation: 'Chats', chat_message: 'Chat messages', note: 'Notes',
  };

  let q = $state('');
  let groups = $state<Group[]>([]);
  let cursor = $state(0);
  let searched = $state('');
  let input: HTMLInputElement | undefined = $state();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let latest = 0;
  const hits = $derived(groups.flatMap((g) => g.hits));
  /** Each group's first hit's index in `hits`, for the cursor. */
  const starts = $derived(groups.map((_, i) => groups.slice(0, i).reduce((n, g) => n + g.hits.length, 0)));

  const close = () => (board.searching = false);

  $effect(() => {
    const text = q.trim();
    clearTimeout(timer);
    if (!text) return void (++latest, (groups = []), (searched = '')); // a search still on its way can't fill it again
    timer = setTimeout(async () => {
      const ticket = ++latest;
      try {
        const found = (await api.get<{ groups: Group[] }>(`/search?${new URLSearchParams({ q: text })}`)).groups;
        if (ticket !== latest) return; // an older search answered late
        clearTimeout(aiming); // new results: a hit the pointer was resting on is gone
        groups = found;
        cursor = 0;
        searched = text;
      } catch {
        toast('Search failed', { tone: 'error' });
      }
    }, 120);
  });

  // The chosen hit stays in view as the arrows move past the list's edge, and when new results come.
  $effect(() => {
    if (hits.length) document.getElementById(`hit-${cursor}`)?.scrollIntoView({ block: 'nearest' });
  });

  // The pointer chooses a hit once it rests on it, not while it passes over on its way (to the footer's Plan again…,
  // which acts on the chosen hit).
  const AIM_MS = 150;
  let aiming: ReturnType<typeof setTimeout> | undefined;
  const aim = (i: number) => { clearTimeout(aiming); aiming = setTimeout(() => (cursor = i), AIM_MS); };

  let opened = false; // a hit was opened: focus goes where it leads, not back where it was

  function go(g: Goal) {
    opened = true;
    close();
    return revealGoal(g);
  }

  function open(hit: Hit | undefined) {
    if (hit?.goal) return void go(hit.goal);
    if (!hit?.event && !hit?.link) return;
    opened = true; // focus goes where it leads, not back to the field the palette was opened from
    close();
    openFound(hit);
  }

  /** Plan again… on a goal (Shift+Enter, or its button): the picker opens for it. */
  function plan(hit: Hit | undefined) {
    if (hit?.kind !== 'goal' || !hit.goal) return;
    opened = true;
    close();
    store.adopt(hit.goal);
    location.hash = '#/'; // the picker is the board's: from another page it would wait there for the board
    board.planning = hit.goal.id;
  }

  function where(hit: Hit): string {
    const e = hit.event;
    if (e) return e.all_day ? dayLabel(e.start, board.today()) : `${dayLabel(dateIn(e.start, board.tz), board.today())} · ${timeIn(e.start, board.tz)}`;
    if (hit.archived) return 'archived'; // a chat put away: search still finds it
    const g = hit.goal;
    if (hit.kind !== 'goal' || !g) return '';
    return g.horizon ? `${HORIZON_NAMES[g.horizon]} · ${periodLabel(g.horizon, g.period_start)}` : `in “${g.parent?.title ?? 'a goal'}”`;
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      clearTimeout(aiming); // the keys choose now: a pointer resting on the list doesn't take it back 150 ms later
      cursor = Math.max(0, Math.min(hits.length - 1, cursor + (e.key === 'ArrowDown' ? 1 : -1)));
    } else if (e.key === 'Enter' && e.shiftKey) {
      e.preventDefault();
      plan(hits[cursor]);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      open(hits[cursor]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
    }
  }

  // Closed without opening anything (Escape, a click outside), focus goes back where it was: the field you were typing in.
  onMount(() => {
    const before = document.activeElement as HTMLElement | null;
    input?.focus();
    const unbind = bind({ escape: close, search: close }, { exclusive: true });
    return () => {
      unbind();
      clearTimeout(aiming); // a rest still timing can't touch a palette that's gone
      if (!opened && before?.isConnected) before.focus();
    };
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && close()}>
  <div class="palette" role="dialog" aria-modal="true" aria-label="Search">
    <div class="field">
      <Icon name="search" size={18} />
      <input bind:this={input} bind:value={q} onkeydown={onKey} placeholder="Search goals, events, contacts, mail, articles, chats, notes…" aria-label="Search"
        role="combobox" aria-expanded={hits.length > 0} aria-controls="search-results" aria-activedescendant={hits[cursor] ? `hit-${cursor}` : undefined} />
    </div>
    <div id="search-results" class="results" role="listbox" aria-label="Found">
      {#each groups as group, gi (group.kind)}
        <div role="group" aria-labelledby="group-{group.kind}">
          <div class="head" id="group-{group.kind}">{NAMES[group.kind] ?? group.kind}</div>
          {#each group.hits as hit, hi (hit.id)}
            {@const i = starts[gi] + hi}
            <!-- The option is what you click: an option can't hold a button (its contents are presentational). -->
            <div id="hit-{i}" role="option" tabindex="-1" aria-selected={i === cursor} class="option" class:on={i === cursor}
              class:done={!!hit.goal?.done_date} onpointerenter={() => aim(i)} onpointerleave={() => clearTimeout(aiming)} onclick={() => open(hit)} onkeydown={onKey}>
              <span class="line">
                <span class="t">{hit.title}{#if hit.goal?.recurring}<span class="muted"> ↻</span>{/if}</span>
                <span class="where">{where(hit)}</span>
              </span>
              {#if hit.snippet.some((s) => s.trim())}
                <span class="snippet">{#each hit.snippet as part, n (n)}{#if n % 2}<mark>{part}</mark>{:else}{part}{/if}{/each}</span>
              {/if}
            </div>
          {/each}
        </div>
      {/each}
    </div>
    {#if searched && !hits.length}<p class="none">Nothing matches “{searched}”.</p>{/if}
    <p class="keys"><kbd>↑</kbd><kbd>↓</kbd> choose · <kbd>Enter</kbd> open ·
      {#if hits[cursor]?.kind === 'goal'}<button class="again" title="Plan again… (Shift+Enter)" aria-label="Plan “{hits[cursor].title}” again"
        onclick={() => plan(hits[cursor])}>Plan “<span class="name">{hits[cursor].title}</span>” again…</button>{:else}<kbd>Shift</kbd><kbd>Enter</kbd> plan a goal again{/if} · <kbd>Esc</kbd> close</p>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 65; background: var(--scrim); display: grid; place-items: start center; padding: 14vh var(--s4) 0; }
  .palette { width: min(100%, 560px); background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); overflow: hidden; animation: pop 140ms var(--ease); }
  @keyframes pop { from { opacity: 0; translate: 0 -6px; } }
  .field { display: flex; align-items: center; gap: var(--s3); padding: 0 var(--s4); height: 52px; border-bottom: 1px solid var(--line); color: var(--ink-3); }
  input { flex: 1; min-width: 0; border: 0; outline: none; background: none; font-size: var(--fs-lg); color: var(--ink); }
  .results { margin: 0; padding: var(--s1); max-height: 56vh; overflow-y: auto; }
  .results:empty { display: none; }
  .head { padding: var(--s2) var(--s3) var(--s1); font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); text-transform: uppercase; letter-spacing: 0.04em; }
  .option { display: flex; flex-direction: column; gap: 2px; padding: var(--s2) var(--s3); border-radius: 6px; color: var(--ink); cursor: pointer; outline: none; }
  .line { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s3); }
  .option.on { background: var(--accent-soft); }
  .again { display: inline-flex; align-items: center; max-width: 60%; height: 20px; padding: 0 8px; border: 1px solid var(--line-strong); border-radius: 10px;
    background: var(--raised); color: var(--ink-2); font-size: var(--fs-xs); white-space: nowrap; }
  .again:hover { color: var(--accent); border-color: var(--accent); }
  .again .name { display: inline-block; min-width: 0; max-width: 24ch; overflow: hidden; text-overflow: ellipsis; }
  .option.done .t { color: var(--ink-3); }
  .t { min-width: 0; overflow-wrap: anywhere; }
  .where { flex: none; font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; }
  .snippet { font-size: var(--fs-sm); color: var(--ink-2); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow-wrap: anywhere; }
  mark { background: var(--accent-soft); color: var(--ink); border-radius: 2px; box-shadow: 0 0 0 1px var(--accent-soft); }
  .none { margin: 0; padding: var(--s3) var(--s4); color: var(--ink-3); }
  .keys { margin: 0; padding: var(--s2) var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-xs); color: var(--ink-3); display: flex; gap: 3px; align-items: center; }
  .keys kbd { padding: 2px 4px; min-width: 0; }
</style>
