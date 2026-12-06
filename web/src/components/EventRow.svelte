<script lang="ts">
  // A calendar event in a list, styled like a goal row so the schedule reads as one list: the calendar icon
  // sits where a goal has its checkbox, because an event can't be checked off. Click opens its details.
  import { board } from '../lib/board.svelte';
  import { eventTime, type CalEvent } from '../lib/events.svelte';
  import { eventBadges, eventColor } from '../lib/view.svelte';
  import Icon from './Icon.svelte';

  /** past: the event is over (its end, or its start when it has no length, is behind the clock), so it reads like a
   *  done goal: faded grey, the time left alone. */
  let { event, start = 0, end = 0, showTime = true, past = false }: { event: CalEvent; start?: number; end?: number; showTime?: boolean; past?: boolean } = $props();
  const badges = $derived(eventBadges(event));
  const time = $derived(eventTime(event, start, end));
</script>

<!-- svelte-ignore a11y_click_events_have_key_events -->
<div
  class="row"
  class:tentative={event.busy === 'tentative'}
  class:free={event.busy === 'free'}
  class:past
  role="button"
  tabindex="-1"
  data-event={event.id}
  aria-label="{event.title}, {time || 'all day'}, {event.calendar}"
  onclick={() => (board.eventDetails = event.id)}
>
  <!-- The same gap a goal row keeps for its caret, so the icon and the goal's circle share one x. -->
  <span class="caret-gap" aria-hidden="true"></span>
  <span class="icon" style:--c={eventColor(event)} title={event.calendar}><Icon name="calendar" size={16} /></span>
  <div class="main">
    {#if showTime && time}<span class="time">{time}</span>{/if}
    <span class="title">{event.title}{#if event.goal_ids.length}<span class="glyph" title="Linked to a goal"><Icon name="link" size={13} /></span>{/if}</span>
    {#if badges.length}
      <span class="meta">{#each badges as b (b.id)}<span class="tag" data-badge={b.badge}>#{b.display}</span>{/each}</span>
    {/if}
  </div>
</div>

<style>
  /* Mirrors GoalRow's geometry so events and goals line up in one list. */
  .row { position: relative; cursor: pointer; flex: none; display: flex; align-items: flex-start; gap: var(--s2); min-height: var(--row-h); padding: 6px var(--s2); border-radius: var(--radius); user-select: none; }
  .row:hover { background: var(--hover); }
  .caret-gap { flex: none; width: 14px; height: 18px; margin: 0 -4px 0 -2px; }
  .icon { flex: none; width: 16px; height: 16px; margin-top: 1px; display: grid; place-items: center; color: var(--c); }
  .main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .title { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
  .tentative .title { font-style: italic; }
  .free .title { color: var(--ink-3); }
  .past .title { color: var(--ink-3); }
  .past .meta { opacity: 0.6; }
  .past .icon { opacity: 0.55; }
  .time { font-family: var(--mono); font-size: var(--fs-xs); color: var(--ink-2); white-space: nowrap; }
  .glyph { display: inline-flex; align-items: center; margin-left: 6px; color: var(--ink-3); vertical-align: -2px; }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; font-size: var(--fs-xs); color: var(--ink-3); }
  .tag { line-height: 15px; font-weight: 500; color: color-mix(in srgb, var(--b) 70%, var(--ink)); }
</style>
