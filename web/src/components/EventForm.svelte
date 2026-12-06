<script lang="ts">
  // A calendar event's fields, for a new event or an edit (P6). Times are wall times in loam's timezone. An edit
  // sends only what you changed, so the calendar keeps everything else as it was (long notes, its timezone). When
  // the calendar refused the write because the event changed there first, the form keeps your values and offers
  // Re-apply: the same change, sent against the version that's now stored.
  import { board } from '../lib/board.svelte';
  import { events, type CalEvent, type EventFields, type WriteResult } from '../lib/events.svelte';
  import { dateIn, timeIn, zoned } from '../lib/format';
  import { addDays } from '../lib/periods';

  let { event = null, day = board.today(), start = '09:00', onDone, onCancel }: {
    event?: CalEvent | null; day?: string; start?: string; onDone: (e?: CalEvent) => void; onCancel: () => void;
  } = $props();

  const tz = board.tz;
  const plus30 = (t: string) => { const m = Math.min(Number(t.slice(0, 2)) * 60 + Number(t.slice(3)) + 30, 23 * 60 + 59); return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`; };
  // svelte-ignore state_referenced_locally
  const init = event
    ? event.all_day
      ? { title: event.title, allDay: true, date: event.start, endDate: addDays(event.end, -1), from: '09:00', to: '09:30' }
      : { title: event.title, allDay: false, date: dateIn(event.start, tz), endDate: dateIn(event.end, tz), from: timeIn(event.start, tz), to: timeIn(event.end, tz) }
    : { title: '', allDay: false, date: day, endDate: day, from: start, to: plus30(start) };
  const span = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);
  let title = $state(init.title);
  let allDay = $state(init.allDay);
  let date = $state(init.date);
  let endDate = $state(init.endDate);
  let from = $state(init.from);
  let to = $state(init.to);
  // svelte-ignore state_referenced_locally
  let location = $state(event?.location ?? '');
  // svelte-ignore state_referenced_locally
  let notes = $state(event?.description ?? '');
  let calendar = $state<number | undefined>(events.timeBlock?.source_id ?? events.writableCalendars[0]?.source_id);
  let busy = $state(false);
  // loam keeps the first 2,000 characters of an event's notes: longer ones are edited in the calendar app,
  // or saving would drop the rest.
  const notesCut = $derived((event?.description ?? '').length >= 2000);
  let refused = $state<{ conflict: boolean; message: string } | null>(null);

  const valid = $derived(!!title.trim() && !!date && (allDay ? endDate >= date : !!from && !!to && (endDate > date || (endDate === date && to > from))));
  const multiDay = $derived(!allDay && endDate !== date);

  /** Moving the start date moves the end with it: the event keeps its length. */
  function moveDate(next: string) {
    endDate = addDays(endDate, span(date, next));
    date = next;
  }

  function fields(): EventFields {
    const times: EventFields = allDay ? { all_day: true, date, end_date: endDate } : { all_day: false, start: zoned(date, from, tz), end: zoned(endDate, to, tz) };
    if (!event) return { title: title.trim(), location: location.trim() || null, description: notes.trim() || null, ...times };
    const out: EventFields = {};
    if (title.trim() !== init.title) out.title = title.trim();
    if (location.trim() !== (event.location ?? '')) out.location = location.trim() || null;
    if (notes.trim() !== (event.description ?? '').trim()) out.description = notes.trim() || null;
    if (allDay !== init.allDay || date !== init.date || endDate !== init.endDate || (!allDay && (from !== init.from || to !== init.to))) Object.assign(out, times);
    return out;
  }

  async function save(e?: SubmitEvent) {
    e?.preventDefault();
    if (!valid || busy) return;
    const changes = fields();
    if (event && !Object.keys(changes).length) return onDone(event); // nothing changed: nothing to send
    busy = true;
    const result: WriteResult = event ? await events.update(event.id, changes) : await events.create({ ...changes, source_id: calendar });
    busy = false;
    if (result.ok) onDone(result.event);
    else refused = { conflict: result.conflict, message: result.message };
  }
</script>

<form class="form" onsubmit={save} aria-label={event ? 'Edit event' : 'New event'}>
  {#if refused}
    <div class="refused" role="alert">
      {#if refused.conflict}
        <strong>This event changed in your calendar; your edit wasn’t applied.</strong>
        <span>Your values are still below. Re-apply them over the calendar’s version, or cancel to keep it.</span>
        <button type="button" class="btn primary" onclick={() => save()} disabled={busy}>Re-apply</button>
      {:else}
        <strong>{refused.message}</strong>
      {/if}
    </div>
  {/if}
  <!-- svelte-ignore a11y_autofocus -->
  <input class="input title" bind:value={title} placeholder="Event title" aria-label="Title" autofocus maxlength="500" />
  {#if !event && events.writableCalendars.length > 1}
    <label class="field"><span>Calendar</span>
      <select class="input" bind:value={calendar} aria-label="Calendar">
        {#each events.writableCalendars as c (c.source_id)}<option value={c.source_id}>{c.name} · {c.integration}</option>{/each}
      </select>
    </label>
  {/if}
  <div class="when">
    <input class="input" type="date" value={date} aria-label="Date" onchange={(e) => e.currentTarget.value && moveDate(e.currentTarget.value)} />
    {#if allDay}
      <span class="muted">to</span>
      <input class="input" type="date" bind:value={endDate} min={date} aria-label="Last day" />
    {:else}
      <input class="input" type="time" step="300" bind:value={from} aria-label="Start" onchange={() => !multiDay && to <= from && (to = plus30(from))} />
      <span class="muted">–</span>
      {#if multiDay}<input class="input" type="date" bind:value={endDate} min={date} aria-label="End date" />{/if}
      <input class="input" type="time" step="300" bind:value={to} aria-label="End" />
    {/if}
    <label class="check"><input type="checkbox" bind:checked={allDay} /> All day</label>
  </div>
  <input class="input" bind:value={location} placeholder="Location or meeting link" aria-label="Location" maxlength="500" />
  <textarea class="input notes" bind:value={notes} placeholder="Notes" aria-label="Notes" rows="3" maxlength="5000" readonly={notesCut}></textarea>
  {#if notesCut}<span class="hint muted">These notes are longer than loam keeps; edit them in your calendar app.</span>{/if}
  <div class="actions">
    <button class="btn primary" disabled={!valid || busy}>{busy ? 'Saving…' : event ? 'Save' : 'Add to calendar'}</button>
    <button type="button" class="btn quiet" onclick={onCancel}>Cancel</button>
  </div>
</form>

<style>
  .form { display: grid; gap: var(--s3); }
  .title { height: 40px; font-size: var(--fs-lg); font-weight: 600; }
  .field { display: grid; gap: 4px; }
  .field > span { font-size: var(--fs-sm); color: var(--ink-2); }
  .when { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .when .input { height: 34px; }
  .check { display: inline-flex; align-items: center; gap: 6px; margin-left: var(--s2); color: var(--ink-2); cursor: pointer; }
  .check input { accent-color: var(--accent); margin: 0; }
  .notes { height: auto; padding: var(--s2) var(--s3); resize: vertical; line-height: 1.45; }
  .actions { display: flex; gap: var(--s2); }
  .hint { margin-top: calc(-1 * var(--s2)); font-size: var(--fs-xs); }
  .notes[readonly] { color: var(--ink-3); }
  .refused { display: grid; gap: 4px; justify-items: start; padding: var(--s3); border: 1px solid var(--danger); border-radius: var(--radius); background: color-mix(in srgb, var(--danger) 8%, transparent); font-size: var(--fs-sm); }
  .refused .btn { margin-top: var(--s1); }
</style>
