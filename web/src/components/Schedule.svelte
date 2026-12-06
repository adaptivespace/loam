<script lang="ts">
  // A day's schedule: the all-day chips, then the timed events and timed goals as one
  // list in time order with the now-line, then nothing else: the untimed goals follow in the column's list. No
  // header and no collapse. The column hands over its timed goal trees, so they aren't repeated below. The
  // calendar legend lives on the column's muted line; "loaded until" and "last synced" notices stay here.
  import type { Snippet } from 'svelte';
  import { agentDone, foldRuns } from '../lib/agentdone.svelte';
  import { board } from '../lib/board.svelte';
  import { events, minutes, type Placed } from '../lib/events.svelte';
  import { periodLabel } from '../lib/format';
  import type { Row } from '../lib/tree';
  import { calendarNote, eventColor, eventOver, eventsOn } from '../lib/view.svelte';
  import DoneRun from './DoneRun.svelte';
  import EventRow from './EventRow.svelte';

  let { date, goals, tree }: { date: string; goals: Row[][]; tree: Snippet<[Row[]]> } = $props();
  const placed = $derived(eventsOn(date));
  const allDay = $derived(placed.filter((p) => p.event.all_day));
  type Entry = { at: number; kind: 'event'; placed: Placed } | { at: number; kind: 'goal'; rows: Row[] } | { at: number; kind: 'now' };
  const timed = $derived.by((): Entry[] => {
    const list: Entry[] = [
      ...placed.filter((p) => !p.event.all_day).map((p): Entry => ({ at: p.start, kind: 'event', placed: p })),
      ...goals.map((rows): Entry => ({ at: minutes(rows[0].goal.start_time!), kind: 'goal', rows })),
    ];
    return list.sort((a, b) => a.at - b.at);
  });
  const isToday = $derived(date === board.today());
  const nowMinutes = $derived.by(() => {
    const parts = new Intl.DateTimeFormat('en-GB', { timeZone: board.tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(board.now);
    const get = (type: string) => Number(parts.find((p) => p.type === type)?.value);
    return get('hour') * 60 + get('minute');
  });
  // The now-line is an entry of its own, before the first one still to come (or last), so it also ends a run of done
  // agent tasks: a run folds only what's on one side of it. Then the runs fold (lib/agentdone, DoneRun).
  const pieces = $derived.by(() => {
    const list: Entry[] = [...timed];
    if (isToday) {
      const i = list.findIndex((e) => e.at > nowMinutes);
      list.splice(i < 0 ? list.length : i, 0, { at: nowMinutes, kind: 'now' });
    }
    return foldRuns(list, (e) => (e.kind === 'goal' ? agentDone(e.rows) : null));
  });
  const keyOf = (e: Entry) => (e.kind === 'event' ? `e${e.placed.event.id}` : e.kind === 'goal' ? `g${e.rows[0].goal.id}` : 'now');
  const count = $derived(placed.length + goals.length);
  const note = $derived(calendarNote(date, !count));
</script>

<!-- Only once a calendar is connected: without one the Day column is just its goals, as before. -->
{#if events.calendars.length}
  <section class="schedule" aria-label="Schedule for {periodLabel('day', date)}">
    {#if note}<p class="note" class:warn={note.warn}>{note.text}</p>{/if}
    {#if allDay.length}
      <div class="allday" aria-label="All day">
        {#each allDay as p (p.event.id)}
          <button class="chip" style:--c={eventColor(p.event)} class:oof={p.event.busy === 'oof'} class:past={date < board.today()} title="{p.event.title} · {p.event.calendar}"
            onclick={() => (board.eventDetails = p.event.id)}>{p.event.title}</button>
        {/each}
      </div>
    {/if}
    {#if timed.length}
      <div class="timed">
        {#each pieces as piece (piece.kind === 'run' ? `r${keyOf(piece.items[0])}` : keyOf(piece.item))}
          {#if piece.kind === 'run'}
            <DoneRun {date} trees={piece.items.map((e) => (e.kind === 'goal' ? e.rows : []))} {tree} />
          {:else if piece.item.kind === 'now'}
            <div class="now" aria-hidden="true"></div>
          {:else if piece.item.kind === 'event'}
            <EventRow event={piece.item.placed.event} start={piece.item.placed.start} end={piece.item.placed.end} past={eventOver(date, piece.item.placed)} />
          {:else}
            {@render tree(piece.item.rows)}
          {/if}
        {/each}
      </div>
    {/if}
    {#if !count && !events.beyondWindow(date)}
      <p class="note">No events</p>
    {/if}
  </section>
{/if}

<style>
  .schedule { display: flex; flex-direction: column; gap: 1px; padding: 0 0 var(--s2); }
  .note { margin: 2px var(--s2) 4px; font-size: var(--fs-xs); color: var(--ink-3); }
  .note.warn { color: var(--warn); }
  .allday { display: flex; flex-wrap: wrap; gap: 4px; padding: 2px var(--s2) 6px; }
  .chip { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; height: 22px; padding: 0 8px; border: 0; border-radius: 11px; font-size: var(--fs-xs); color: var(--ink-2); background: color-mix(in srgb, var(--c) 14%, var(--surface)); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c) 35%, transparent); }
  .chip:hover { color: var(--ink); }
  .chip.oof { background: repeating-linear-gradient(135deg, color-mix(in srgb, var(--c) 18%, var(--surface)) 0 4px, var(--surface) 4px 8px); }
  .chip.past { color: var(--ink-3); }
  .timed { display: flex; flex-direction: column; gap: 1px; }
  .now { height: 2px; margin: 1px var(--s1); border-radius: 1px; background: var(--accent); position: relative; }
  .now::before { content: ''; position: absolute; left: -4px; top: -3px; width: 8px; height: 8px; border-radius: 50%; background: var(--accent); }
</style>
