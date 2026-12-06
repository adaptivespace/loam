<script lang="ts">
  // A calendar event's details: when, where, which calendar; "Make a goal from this event" and "Link to goal"
  // (events are not goals). An event in a writable calendar can be edited and deleted here (P6); the change goes to the
  // calendar first. A repeating event stays read-only: edit it in the calendar app.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { connection } from '../lib/connection.svelte';
  import { events, hhmm, type CalEvent } from '../lib/events.svelte';
  import { ago, dateIn, dayLabel, duration, linkify, timeIn } from '../lib/format';
  import { bind } from '../lib/keys';
  import { store, type Goal } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { tagKey } from '../lib/tags';
  import { toast } from '../lib/toasts.svelte';
  import { eventColor } from '../lib/view.svelte';
  import EventForm from './EventForm.svelte';
  import Icon from './Icon.svelte';

  let { id }: { id: number } = $props();
  const event = $derived<CalEvent | undefined>(events.events[id]);
  const calendar = $derived(event ? events.calendarOf(event) : undefined);
  let dialogEl: HTMLElement | undefined = $state();
  let fetched = $state<Record<string, Goal>>({});
  let editing = $state(false);
  let deleting = $state(false);

  async function remove() {
    if (!event) return;
    const { title, calendar: name } = event;
    const result = await events.remove(event.id);
    if (result.ok) {
      close();
      toast(`Deleted “${title}” from ${name}`);
    } else toast(result.message, { tone: 'error' });
  }

  const when = $derived.by(() => {
    if (!event) return '';
    if (event.all_day) {
      const last = new Date(Date.parse(event.end) - 86_400_000).toISOString().slice(0, 10);
      return last === event.start ? `${dayLabel(event.start, board.today())} · all day` : `${dayLabel(event.start, board.today())} – ${dayLabel(last, board.today())}`;
    }
    const tz = board.tz;
    const d = dateIn(event.start, tz), endDay = dateIn(event.end, tz);
    const span = Math.round((Date.parse(event.end) - Date.parse(event.start)) / 60_000);
    const end = endDay === d ? timeIn(event.end, tz) : `${dayLabel(endDay, board.today())}, ${timeIn(event.end, tz)}`;
    return `${dayLabel(d, board.today())} · ${timeIn(event.start, tz)}${span > 0 ? `–${end} (${duration(span)})` : ''}`;
  });
  const linked = $derived(event ? event.goal_ids.map((g) => store.goals[g] ?? fetched[g] ?? null) : []);

  $effect(() => {
    for (const g of event?.goal_ids ?? []) {
      if (!store.goals[g] && !fetched[g]) api.get<Goal>(`/goals/${g}`).then((goal) => (fetched = { ...fetched, [g]: goal })).catch(() => {});
    }
  });

  const close = () => (board.eventDetails = null);
  async function makeGoal() {
    if (!event) return;
    const goal = await events.makeGoal(event.id);
    if (goal) {
      toast(`Added “${goal.title}” to ${dayLabel(goal.period_start!, board.today())}`, { action: { label: 'Open', run: () => (board.details = goal.id) } });
      board.goTo('day', goal.period_start);
    }
  }
  function openGoal(g: Goal) {
    close();
    board.details = g.id;
  }

  onMount(() => {
    dialogEl?.focus();
    return bind({ escape: () => (editing ? (editing = false) : deleting ? (deleting = false) : close()) }, { exclusive: true });
  });
</script>

<!-- Text with its http(s) links clickable (a meeting link in the description, an address in the location). -->
{#snippet withLinks(text: string)}
  {#each linkify(text) as part, i (i)}{#if part.href}<a href={part.href} target="_blank" rel="noreferrer noopener">{part.text}</a>{:else}{part.text}{/if}{/each}
{/snippet}

{#if event}
  <div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && !board.linking && close()}>
    <div class="dialog" role="dialog" aria-modal="true" aria-label="Event details" tabindex="-1" bind:this={dialogEl}>
      <header>
        <span class="crumb" style:--c={eventColor(event)}><span class="dot"></span>{event.calendar}<span class="muted"> · {event.integration}</span></span>
        <button class="icon-btn" aria-label="Close" title="Close (Esc)" onclick={close}><Icon name="close" size={18} /></button>
      </header>
      {#if editing}
        <div class="edit"><EventForm {event} onDone={() => (editing = false)} onCancel={() => (editing = false)} /></div>
      {:else}
      <h2 class="title">{event.title}</h2>
      {#if event.writable}
        <!-- Calendar writes go to the calendar first: never offline. -->
        <fieldset class="needs-connection" disabled={!connection.online}><div class="tools">
          {#if deleting}
            <span class="ask" role="alert">Delete it from {event.calendar}? loam can’t undo this.</span>
            <!-- svelte-ignore a11y_autofocus -->
            <button class="btn quiet" autofocus onclick={() => (deleting = false)}>Cancel</button>
            <button class="btn quiet danger" onclick={remove}>Delete</button>
          {:else}
            <button class="btn" onclick={() => (editing = true)}>Edit</button>
            <button class="btn quiet danger" onclick={() => (deleting = true)}><Icon name="trash" size={15} />Delete</button>
          {/if}
        </div></fieldset>
      {/if}
      <dl>
        <dt><Icon name="clock" size={15} /></dt><dd>{when}{#if event.series}<span class="muted"> · ↻ repeats</span>{/if}</dd>
        {#if event.location}<dt><Icon name="pin" size={15} /></dt><dd>{@render withLinks(event.location)}</dd>{/if}
        {#if event.tags.length}
          <dt><Icon name="tag" size={15} /></dt>
          <dd class="tags">{#each event.tags as t (t)}<span class="tag" data-badge={tagStore.badgeOf(t)}>#{tagStore.display(tagKey(t))}</span>{/each}</dd>
        {/if}
        {#if event.description}<dt><Icon name="notes" size={15} /></dt><dd class="desc">{@render withLinks(event.description)}</dd>{/if}
        {#if event.url}<dt><Icon name="link" size={15} /></dt><dd><a href={event.url} target="_blank" rel="noreferrer noopener">{event.url}</a></dd>{/if}
      </dl>

      <section class="links" aria-label="Linked goals"><fieldset class="needs-connection" disabled={!connection.online}>
        <h3 class="label">Goals</h3>
        {#each event.goal_ids as gid, i (gid)}
          {@const g = linked[i]}
          <div class="linked" class:done={!!g?.done_date}>
            <span class="mini" style:--c={g?.color ?? 'var(--ink-3)'}></span>
            {#if g}<button class="goal" onclick={() => openGoal(g)}>{g.title}</button>{:else}<span class="muted">{gid}</span>{/if}
            <button class="icon-btn small" aria-label="Unlink" title="Unlink" onclick={() => events.unlink(event.id, gid)}><Icon name="close" size={14} /></button>
          </div>
        {/each}
        <div class="actions">
          <button class="btn" onclick={makeGoal}><Icon name="plus" size={15} />Make a goal from this event</button>
          <button class="btn quiet" onclick={() => (board.linking = event.id)}><Icon name="link" size={15} />Link to goal…</button>
        </div>
      </fieldset></section>
      {/if}

      <footer>
        <span class="meta">
          {#if calendar?.health && calendar.health !== 'ok'}<span class="warn">{calendar.integration}: {calendar.health.replace('_', ' ')} · </span>{/if}
          {#if event.writable}Changes go straight to {event.calendar}{:else if event.series}Repeats · edit it in your calendar app{:else}Read-only in loam · edit it in your calendar app{/if}{#if calendar?.last_success_at} · synced {ago(calendar.last_success_at, board.now)}{/if}
        </span>
      </footer>
    </div>
  </div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; background: var(--scrim); display: grid; place-items: center; padding: var(--s6) var(--s4); animation: fade 140ms ease-out; }
  .dialog { width: min(560px, 100%); max-height: 100%; overflow-y: auto; display: flex; flex-direction: column; background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); outline: none; animation: pop 160ms var(--ease); }
  @keyframes fade { from { opacity: 0; } }
  @keyframes pop { from { opacity: 0; scale: 0.98; translate: 0 6px; } }
  header { display: flex; justify-content: space-between; align-items: center; gap: var(--s3); padding: var(--s3) var(--s3) 0 var(--s5); }
  .crumb { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c); }
  .icon-btn { width: 32px; height: 32px; display: grid; place-items: center; border: 0; background: none; border-radius: 6px; color: var(--ink-3); flex: none; }
  .icon-btn:hover { background: var(--hover); color: var(--ink); }
  .icon-btn.small { width: 24px; height: 24px; }
  .edit { padding: var(--s3) var(--s5) var(--s4); }
  .tools { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); margin: var(--s3) var(--s5) 0; }
  .tools .btn { height: 28px; }
  .ask { font-size: var(--fs-sm); color: var(--ink-2); }
  .title { margin: var(--s3) var(--s5) 0; font-size: 22px; font-weight: 700; letter-spacing: -0.02em; line-height: 1.25; overflow-wrap: anywhere; }
  dl { margin: var(--s4) var(--s5) 0; display: grid; grid-template-columns: 20px 1fr; gap: var(--s2) var(--s3); align-items: baseline; }
  dt { color: var(--ink-3); display: flex; align-items: center; height: 18px; }
  dd { margin: 0; overflow-wrap: anywhere; }
  .desc { white-space: pre-wrap; color: var(--ink-2); font-size: var(--fs-sm); max-height: 200px; overflow-y: auto; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag { display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: 11px; background: var(--hover); font-size: var(--fs-sm); color: var(--ink-2); }
  .tag[data-badge] { background: color-mix(in srgb, var(--b) 16%, transparent); color: var(--ink); }
  a { color: var(--accent); }
  .links { margin: var(--s5) var(--s5) var(--s4); display: flex; flex-direction: column; gap: var(--s2); }
  .links h3 { margin: 0; }
  .linked { display: flex; align-items: center; gap: var(--s2); min-height: 28px; }
  .mini { flex: none; width: 10px; height: 10px; border-radius: 50%; border: 1.5px solid var(--c); }
  .linked.done .mini { background: var(--c); }
  .goal { flex: 1; min-width: 0; border: 0; background: none; padding: 0; text-align: left; color: var(--ink); overflow-wrap: anywhere; }
  .goal:hover { color: var(--accent); }
  .linked.done .goal { color: var(--ink-3); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); margin-top: var(--s1); }
  footer { padding: var(--s2) var(--s5); border-top: 1px solid var(--line); }
  .meta { font-size: var(--fs-xs); color: var(--ink-3); }
  .warn { color: var(--warn); }
</style>
