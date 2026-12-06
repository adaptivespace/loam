<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { api } from '../lib/api';
  import { edit } from '../lib/actions';
  import { agentStore } from '../lib/agentstore.svelte';
  import { board } from '../lib/board.svelte';
  import { connection } from '../lib/connection.svelte';
  import { drafts } from '../lib/drafts';
  import { events } from '../lib/events.svelte';
  import { ago, dayLabel, HORIZON_NAMES, periodLabel, shortPeriod } from '../lib/format';
  import { bind } from '../lib/keys';
  import { renderMarkdown } from '../lib/markdown';
  import { HORIZONS } from '../lib/periods';
  import { MAX_DEPTH, store, type Editable, type Goal } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { pullTags, tagKey } from '../lib/tags';
  import { toast } from '../lib/toasts.svelte';
  import { ceilingNote, LEVEL_NAMES, SOURCE_LEVELS, type SourceLevel } from '../lib/agents';
  import { FreshCode } from '../lib/freshcode.svelte';
  import Attachments from './Attachments.svelte';
  import CodeField from './CodeField.svelte';
  import CommentThread from './CommentThread.svelte';
  import Icon from './Icon.svelte';
  import RepeatControl from './RepeatControl.svelte';

  let { id }: { id: string } = $props();
  const goal = $derived(store.goals[id]);
  let title = $state('');
  let notes = $state('');
  let editingNotes = $state(false);
  let editingTime = $state(false);
  let sub = $state('');
  let titleEl: HTMLTextAreaElement | undefined = $state();
  let notesEl: HTMLTextAreaElement | undefined = $state();
  let dialogEl: HTMLElement | undefined = $state();
  let moreEl: HTMLElement | undefined = $state();

  // The fields follow the stored goal (undo, a refresh, an agent's edit), except one you're in or one holding text that
  // isn't saved yet (a cancelled "this one or following?", a draft brought back, a save on its way): that keeps what
  // you typed.
  let shown = { id: '', title: '', notes: '' }; // what the fields last took from the store
  $effect(() => {
    if (!goal) return void (board.details = null);
    const { id: gid, title: t, notes_md: n } = goal;
    untrack(() => {
      const switched = gid !== shown.id;
      if (switched || (document.activeElement !== titleEl && title === shown.title)) title = t;
      if (switched || (document.activeElement !== notesEl && notes === shown.notes && notes !== sentNote)) notes = n;
      shown = { id: gid, title: t, notes: n };
      if (switched) void restore(gid);
    });
  });

  const html = $derived(renderMarkdown(notes));
  // Offline only the tick and new subgoals work on a goal the server has; one captured offline changes as well,
  // but making it repeat, comments and files need the server.
  const frozen = $derived(!store.editable(id));
  const crumb = $derived(goal ? (goal.horizon === null ? 'Checklist item' : goal.horizon === 'life' ? 'Life' : `${HORIZON_NAMES[goal.horizon]} · ${periodLabel(goal.horizon, goal.period_start)}`) : '');
  const parent = $derived(goal?.parent_id ? (store.goals[goal.parent_id] ?? goal.parent) : null);
  const kids = $derived(goal && !goal.recurring ? store.childrenOf(goal.id, board.today()) : []);
  const canHaveKids = $derived(!!goal && !goal.recurring && store.ancestors(goal).length < MAX_DEPTH);
  const tags = $derived(goal ? [...goal.tags].sort((a, b) => pinRank(a) - pinRank(b)) : []);
  // A goal in its own horizon under a parent should sit at a shorter horizon, inside the parent's period.
  // Not enforced: just said, in amber.
  const warning = $derived.by(() => {
    if (!goal?.horizon || !parent?.horizon) return '';
    if (HORIZONS.indexOf(goal.horizon) >= HORIZONS.indexOf(parent.horizon)) return `${HORIZON_NAMES[goal.horizon]} isn’t shorter than its parent’s horizon (${HORIZON_NAMES[parent.horizon]}).`;
    if (parent.period_start && goal.period_start && (goal.period_start < parent.period_start || goal.period_start > parent.period_end!)) {
      return `Planned outside its parent’s period (${periodLabel(parent.horizon, parent.period_start)}).`;
    }
    return '';
  });

  // The ritual's history: the other copies in this goal's family, earlier ones and ones planned ahead.
  let family = $state<Goal[]>([]);
  $effect(() => {
    const current = id;
    family = [];
    api.get<{ goals: Goal[] }>(`/goals/${current}/history`).then((r) => { if (board.details === current) family = r.goals.filter((g) => g.id !== current); }).catch(() => {});
  });
  const planned = $derived.by(() => {
    const at = (g: Goal) => g.period_start ?? '';
    const mine = goal?.period_start ?? '';
    const label = (g: Goal) => (g.horizon ? periodLabel(g.horizon, g.period_start) : 'Life');
    const before = family.filter((g) => at(g) < mine).sort((a, b) => (at(a) < at(b) ? -1 : 1)).map((g) => ({ id: g.id, label: label(g) }));
    const ahead = family.filter((g) => at(g) >= mine).sort((a, b) => (at(a) < at(b) ? -1 : 1)).map((g) => ({ id: g.id, label: label(g) }));
    return { before, ahead };
  });
  function openCopy(copyId: string) {
    const g = family.find((f) => f.id === copyId);
    if (g) store.adopt(g);
    void leave(copyId);
  }

  function pinRank(t: string) {
    const i = tagStore.pinned.findIndex((p) => p.key === tagKey(t));
    return i < 0 ? 99 : i;
  }
  /** Every way out of the sheet (Esc, ×, the scrim, the parent, a subgoal, a copy) saves what you typed first. On a
   *  repeating goal that asks how far; cancelled, the sheet still goes (the owner's decision): the note waits in its
   *  draft, brought back the next time it opens, and a title edit is dropped. You're never kept in the sheet. */
  async function leave(next: string | null = null) {
    if (!(await save())) keepNotes();
    board.details = next;
  }
  function openMenu() {
    const r = moreEl!.getBoundingClientRect();
    board.openMenu(id, { x: r.left, y: r.bottom + 4 }); // flips above the footer when there's no room below
  }

  // A press on the scrim leaves, and it's the sheet's alone: the "this one or following?" leaving raises is up before
  // the press reaches the window, and would take it for a click outside itself, cancelling at once.
  function pressScrim(e: PointerEvent) {
    if (e.target !== e.currentTarget || board.scope || board.tagging) return;
    e.stopPropagation();
    void leave();
  }

  /** The title and the note where they differ from the stored goal; null when neither does. An empty title isn't one:
   *  it goes back to what's stored. */
  function changes(g: Goal): Editable | null {
    if (!title.trim()) title = g.title;
    const patch: Editable = { ...(title !== g.title ? { title } : {}), ...(notes !== g.notes_md ? { notes_md: notes } : {}) };
    return Object.keys(patch).length ? patch : null;
  }

  // One save at a time: leaving while a blur's "this one or following?" is open waits for that answer, not a second ask.
  let saving: Promise<boolean> | null = null;
  /** Save the title and the note (leaving a field, or the sheet). False when a repeating goal's question was cancelled:
   *  the text stays in its field, and so does the note's draft. */
  function save(): Promise<boolean> {
    saving ??= (async () => {
      const g = goal;
      const patch = g && changes(g);
      if (!g || !patch) return true;
      if (!(await edit(g.id, patch, ('title' in patch ? titleEl : dialogEl) ?? null))) return false;
      if (patch.notes_md !== undefined) void settled(g.id, patch.notes_md);
      return true;
    })().finally(() => (saving = null));
    return saving;
  }
  // Leaving a field saves it, but not as the sheet goes: Chromium blurs a field it removes, just ahead of the teardown,
  // which is what saves then (and can't ask). So a blur's save waits a microtask, past the teardown.
  let gone = false;
  async function saveOnBlur() {
    await Promise.resolve();
    return !gone && (await save());
  }
  async function leaveNotes() {
    if (!(await saveOnBlur())) return;
    // A press that took the focus from the note (×, the parent) ends first: the note shown instead of its field is
    // shorter, so the sheet, centred, would shrink under the pointer, and the click would land beside the button.
    // It ends with its pointerup, and its click comes in the same task, so the field goes a task later; or with a
    // pointercancel (a press the browser took over).
    if (dialogEl?.matches(':active')) await new Promise<void>((done) => {
      const end = (e: Event) => {
        window.removeEventListener('pointerup', end, true);
        window.removeEventListener('pointercancel', end, true);
        if (e.type === 'pointerup') setTimeout(done);
        else done();
      };
      window.addEventListener('pointerup', end, true);
      window.addEventListener('pointercancel', end, true);
    });
    editingNotes = false;
  }

  // The note is kept in this browser as you type it (lib/drafts), until its save lands, and brought back when the sheet
  // opens again: closing the tab, a reload, a crash or leaving the board can't lose it, on a repeating goal either,
  // where nothing is saved without its question.
  // staff-engineer: base records which note a draft was typed over, so one from before a change elsewhere is offered,
  // not merged (unlike a vault note's); etag is the goal's modified_at, unused.
  const draftOf = (goalId: string) => `goal:${goalId}`;
  function keepNotes() {
    if (!goal) return;
    if (notes === goal.notes_md) void drafts.del(draftOf(goal.id));
    else void drafts.put({ key: draftOf(goal.id), text: notes, etag: goal.modified_at, base: goal.notes_md, at: new Date().toISOString() });
  }
  // The note on its way, until its save lands: one that fails puts the stored note back, and the field keeps yours.
  let sentNote: string | null = null;
  /** The draft goes once its save has landed, not when it's sent. Failed, your text stays in its field and in its
   *  draft, for the next way out (or the next time the sheet opens) to save. A newer draft (typed since) stays too. */
  async function settled(goalId: string, sent: string) {
    sentNote = sent;
    await store.saved(goalId);
    if (sentNote === sent) sentNote = null;
    if (store.goals[goalId]?.notes_md !== sent) {
      if (!gone && shown.id === goalId && notes === sent) editingNotes = true;
      return;
    }
    const d = await drafts.get(draftOf(goalId));
    if (d?.text === sent) void drafts.del(d.key);
  }
  /** Bring a draft back into the field, when the sheet shows the stored note. One typed over a note that has changed
   *  since (an agent, another device) isn't put over it unasked: a toast offers it, and it's kept until then. */
  async function restore(goalId: string) {
    const d = await drafts.get(draftOf(goalId));
    const g = store.goals[goalId];
    if (gone || !d || !g || shown.id !== goalId || notes !== g.notes_md) return; // closed, moved on, or already typing
    if (d.text === g.notes_md) return void drafts.del(d.key);
    const take = () => {
      if (shown.id !== goalId) return;
      notes = d.text;
      editingNotes = true;
    };
    if (d.base === g.notes_md) return take();
    toast(`A draft of this note from before it changed (${ago(d.at)})`, { action: { label: 'Restore draft', run: take } });
  }
  async function editNotes() {
    editingNotes = true;
    await tick();
    notesEl?.focus();
  }
  function setTime(field: 'start_time' | 'end_time', value: string) {
    if (!goal) return;
    const v = value || null;
    if (field === 'start_time' && !v) return void edit(id, { start_time: null, end_time: null });
    if (field === 'end_time' && v && goal.start_time && v <= goal.start_time) return toast('End must be after start', { tone: 'error' });
    void edit(id, { [field]: v });
  }
  function clearTime() {
    editingTime = false;
    void edit(id, { start_time: null, end_time: null });
  }
  // A task's ceiling: yours alone, straight to the server (it may ask the code: raising or removing one).
  const ceilingGate = new FreshCode();
  let ceilingWanted = $state<SourceLevel | null | undefined>(undefined);
  async function setCeiling(value: string) {
    ceilingWanted = value === '' ? null : (value as SourceLevel);
    try {
      const saved = await api.patch<Goal>(`/goals/${encodeURIComponent(id)}`, ceilingGate.with({ ceiling: ceilingWanted }));
      ceilingGate.done();
      ceilingWanted = undefined;
      void store.refresh();
      toast(saved.ceiling ? `Ceiling: ${saved.ceiling}` : 'No ceiling: its runs read up to its clearance');
    } catch (err) {
      if (!ceilingGate.caught(err)) toast('Couldn’t change the ceiling', { tone: 'error' });
    }
  }
  const assigneeAgent = $derived(goal?.assignee_id != null ? agentStore.list.find((a) => a.id === goal!.assignee_id) : undefined);
  function assign(value: string) {
    const agent = agentStore.list.find((a) => a.id === Number(value));
    void edit(id, { assignee_id: agent?.id ?? null, assignee: agent?.name ?? null });
  }
  function removeTag(t: string) {
    const entry = store.setTags([id], (list) => list.filter((x) => tagKey(x) !== tagKey(t)));
    toast(`Removed #${t}`, { action: { label: 'Undo', run: () => entry && store.undo(entry) } });
  }
  function addSub(e: KeyboardEvent) {
    if (e.key === 'Escape') return inputKeys(e);
    if (e.key !== 'Enter' || e.isComposing || !sub.trim() || !goal) return;
    e.preventDefault();
    store.create({ horizon: null, period_start: null, ...pullTags(sub), parent_id: goal.id });
    board.setOpen(goal.id, true);
    sub = '';
  }
  function inputKeys(e: KeyboardEvent) {
    // Esc leaves the field (saving it); a second Esc closes the modal.
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); (e.target as HTMLElement).blur(); dialogEl?.focus(); }
    if (e.key === 'Enter' && e.target === titleEl) { e.preventDefault(); titleEl!.blur(); }
  }

  // A modal: it owns the keyboard (the board below ignores keys) and takes focus while open. Gone another way than
  // leave() (the page changed under it, the goal was deleted), a plain goal saves what's unsaved; a repeating one can't
  // ask any more, so its note waits in its draft.
  onMount(() => {
    const before = document.activeElement as HTMLElement | null;
    dialogEl?.focus();
    const unbind = bind({ escape: () => void leave(), menu: openMenu, tag: () => void (board.tagging = [id]) }, { exclusive: true });
    return () => {
      gone = true;
      unbind();
      const g = store.goals[shown.id];
      const patch = g && !g.recurring && changes(g);
      if (patch) {
        store.update(g.id, patch);
        if (patch.notes_md !== undefined) void settled(g.id, patch.notes_md);
      }
      before?.focus?.();
    };
  });
</script>

{#if goal}
  <div class="scrim" role="presentation" onpointerdown={pressScrim}>
    <div class="dialog" role="dialog" aria-modal="true" aria-label="Goal details" tabindex="-1" bind:this={dialogEl}>
      <header>
        <span class="crumb">
          {crumb}{#if goal.recurring}<span class="repeats"> · ↻ repeats</span>{/if}
          {#if parent}<button class="parent" onclick={() => leave(parent.id)} title="Open the parent goal">↑ {parent.title}</button>{/if}
        </span>
        <button class="icon-btn" aria-label="Close details" title="Close (Esc)" onclick={() => leave()}><Icon name="close" size={18} /></button>
      </header>

      <div class="title-row">
        <button class="check" class:done={!!goal.done_date} style:--c={goal.color ?? 'var(--ink-3)'}
          aria-label={goal.done_date ? 'Mark not done' : 'Mark done'} onclick={() => store.toggleDone(id, board.today())}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 8.3l2.2 2.2 4.8-5" /></svg>
        </button>
        <textarea bind:this={titleEl} bind:value={title} rows="1" class="title" aria-label="Title" disabled={frozen} onblur={saveOnBlur} onkeydown={inputKeys}></textarea>
      </div>
      {#if !connection.online}
        <p class="offline-note" role="note">{frozen ? 'Offline: you can tick it and add subgoals. The rest needs a connection.' : 'Captured offline: your changes wait for the connection. Repeating, comments and files need one.'}</p>
      {/if}
      {#if goal.done_date}<p class="done-note">Done {goal.done_date === board.today() ? 'today' : dayLabel(goal.done_date, board.today())}</p>{/if}
      {#if goal.skipped}<p class="done-note">Skipped · <button class="link" disabled={frozen} onclick={() => store.restore(goal)}>Restore this one</button></p>{/if}
      {#if warning}<p class="warning" role="note">⚠ {warning}</p>{/if}

      <div class="body">
        {#if editingNotes}
          <textarea bind:this={notesEl} bind:value={notes} class="notes-input" aria-label="Notes" disabled={frozen}
            placeholder="Markdown: **bold**, - lists, [links](https://…)" oninput={keepNotes} onblur={leaveNotes} onkeydown={inputKeys}></textarea>
        {:else if notes.trim()}
          <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
          <div class="md" title={frozen ? 'Needs a connection to edit' : 'Click to edit'} onclick={(e) => !frozen && !(e.target as Element).closest('a') && editNotes()}>{@html html}</div>
        {/if}

        {#if goal.horizon === 'day' && (goal.start_time || editingTime)}
          {@const linked = events.linkedTo(goal.id)}
          <!-- The time of a goal linked to an event loam can't write (or to several events) comes from the calendar (P6). -->
          {@const locked = linked.length > 1 || linked.some((e) => !e.writable)}
          <div class="time">
            <Icon name="clock" size={16} />
            <input type="time" step="900" value={goal.start_time ?? ''} aria-label="Start time" disabled={locked || frozen} onchange={(e) => setTime('start_time', e.currentTarget.value)} />
            <span class="muted">–</span>
            <input type="time" step="900" value={goal.end_time ?? ''} aria-label="End time" disabled={locked || frozen || !goal.start_time} onchange={(e) => setTime('end_time', e.currentTarget.value)} />
            {#if locked}
              <span class="muted small">from {linked.length > 1 ? `${linked.length} events` : `“${linked[0].title}”`} · edit it in your calendar</span>
            {:else if !linked.length}
              <button class="icon-btn small" aria-label="Remove time" title="Remove time" disabled={frozen} onclick={clearTime}><Icon name="close" size={14} /></button>
            {/if}
          </div>
        {/if}

        <div class="tags" aria-label="Tags">
          {#each tags as t (t)}
            <span class="tag" data-badge={tagStore.badgeOf(t)}>
              #{t}<button aria-label="Remove #{t}" title="Remove #{t}" disabled={frozen} onclick={() => removeTag(t)}>×</button>
            </span>
          {/each}
          <button class="adder" disabled={frozen} onclick={() => (board.tagging = [id])}><Icon name="tag" size={15} />{tags.length ? 'Tag' : 'Add tag'} <kbd>#</kbd></button>
        </div>

        <!-- By id, so a rename meanwhile changes nothing; the whole series, on a repeating goal; None hands it
             back. A deleted agent shows until it's changed. -->
        <label class="assign">
          <span class="label">Assigned to</span>
          <select class="input" value={goal.assignee_id ?? ''} disabled={frozen} onchange={(e) => assign(e.currentTarget.value)}>
            <option value="">None</option>
            {#if goal.assignee_id !== null && !agentStore.list.some((a) => a.id === goal.assignee_id)}<option value={goal.assignee_id} disabled>{goal.assignee}</option>{/if}
            {#each agentStore.list as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
          </select>
        </label>
        {#if goal.assignee_id !== null}
          <label class="assign">
            <span class="label">Ceiling</span>
            <select class="input" value={goal.ceiling ?? ''} disabled={frozen || !connection.online} onchange={(e) => setCeiling(e.currentTarget.value)}>
              <option value="">None</option>
              {#each SOURCE_LEVELS as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}
            </select>
          </label>
          {#if assigneeAgent}<p class="hint">{ceilingNote(assigneeAgent.name, assigneeAgent.clearance, goal.ceiling)}</p>{/if}
          {#if ceilingGate.asked}<CodeField bind:code={ceilingGate.code} said={ceilingGate.asked} tries={ceilingGate.tries} onenter={() => setCeiling(ceilingWanted ?? '')} />{/if}
        {/if}

        <div class="adders">
          {#if !notes.trim() && !editingNotes}
            <button class="adder" disabled={frozen} onclick={editNotes}><Icon name="notes" size={16} />Add note</button>
          {/if}
          {#if goal.horizon === 'day' && !goal.start_time && !editingTime}
            <button class="adder" disabled={frozen} onclick={() => (editingTime = true)}><Icon name="clock" size={16} />Add time</button>
          {/if}
          <button class="adder" disabled={!connection.online} onclick={() => (board.planning = id)}><Icon name="repeat" size={16} />Plan again…</button>
        </div>
        {#if planned.before.length || planned.ahead.length}
          <p class="history">
            {#if planned.before.length}<span>Planned before: {#each planned.before as c, i (c.id)}{#if i}, {/if}<button class="link" onclick={() => openCopy(c.id)}>{c.label}</button>{/each}</span>{/if}
            {#if planned.ahead.length}<span>Planned again: {#each planned.ahead as c, i (c.id)}{#if i}, {/if}<button class="link" onclick={() => openCopy(c.id)}>{c.label}</button>{/each}</span>{/if}
          </p>
        {/if}

        <fieldset class="needs-connection" disabled={!connection.online}><RepeatControl {goal} /></fieldset>

        {#if kids.length || canHaveKids}
          <section class="outline" aria-label="Subgoals">
            <h3 class="label">Subgoals{#if kids.length}<span class="count">&nbsp;· {store.progressOf(goal, board.today()).done}/{store.progressOf(goal, board.today()).total}</span>{/if}</h3>
            {#each kids as k (k.id)}
              <div class="kid" class:done={!!k.done_date}>
                <button class="mini-check" style:--c={k.color ?? 'var(--ink-3)'} aria-label={k.done_date ? 'Mark not done' : 'Mark done'}
                  onclick={() => store.toggleDone(k.id, board.today())}><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 8.3l2.2 2.2 4.8-5" /></svg></button>
                <button class="kid-title" onclick={() => leave(k.id)}>{k.title}{#if k.recurring} ↻{/if}</button>
                {#if k.horizon}<span class="pill">{shortPeriod(k.horizon, k.period_start)}</span>{/if}
              </div>
            {/each}
            {#if canHaveKids}
              <input class="sub-input" bind:value={sub} onkeydown={addSub} placeholder="Add a subgoal · Enter" aria-label="New subgoal" />
            {/if}
          </section>
        {/if}

        <!-- By the sheet's id, not goal.id: a refresh replaces the goal object, and a prop read through it re-ran their
             loads, re-mounting the comment you were typing. Keyed by it too: another goal opened from the sheet
             starts with an empty comment field, never this one's half-written comment, which Ctrl+Enter would post there. -->
        <fieldset class="needs-connection" disabled={!connection.online}>
          {#key id}
            <Attachments goalId={id} />
            <CommentThread goalId={id} />
          {/key}
        </fieldset>
      </div>

      <footer>
        <button class="icon-btn" bind:this={moreEl} aria-label="Actions" aria-haspopup="menu" title="Actions (Shift F10)" onclick={openMenu}>
          <Icon name="more" size={18} />
        </button>
        <span class="meta">Created by {goal.created_by} · {ago(goal.created_at)}{#if goal.modified_at !== goal.created_at} · edited {ago(goal.modified_at)}{#if goal.modified_by !== goal.created_by} by {goal.modified_by}{/if}{/if}</span>
      </footer>
    </div>
  </div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; background: var(--scrim); display: grid; place-items: center; padding: var(--s6) var(--s4); animation: fade 140ms ease-out; }
  .dialog {
    width: min(680px, 100%); max-height: min(860px, 100%); min-height: 320px; overflow-y: auto; display: flex; flex-direction: column;
    background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); outline: none; animation: pop 160ms var(--ease);
  }
  @keyframes fade { from { opacity: 0; } }
  @keyframes pop { from { opacity: 0; scale: 0.98; translate: 0 6px; } }
  header { display: flex; justify-content: space-between; align-items: center; gap: var(--s3); padding: var(--s3) var(--s3) 0 var(--s6); }
  .crumb { min-width: 0; display: flex; align-items: baseline; flex-wrap: wrap; gap: 0 var(--s3); font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .repeats { font-weight: 500; color: var(--ink-3); }
  .parent { border: 0; background: none; padding: 0; font-weight: 500; color: var(--ink-3); max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .parent:hover { color: var(--accent); }
  .icon-btn { width: 32px; height: 32px; display: grid; place-items: center; border: 0; background: none; border-radius: 6px; color: var(--ink-3); flex: none; }
  .icon-btn:hover { background: var(--hover); color: var(--ink); }
  .icon-btn.small { width: 24px; height: 24px; }
  .title-row { display: flex; gap: var(--s4); align-items: flex-start; padding: var(--s4) var(--s6) 0; }
  /* The whole title, on as many lines as it takes: the browser sizes the field to its text, as it opens, as you
     type, at any width. A height set from scrollHeight was measured before the title was in the field, so it stayed
     one line. staff-engineer: field-sizing is Chromium's (Chrome on the Mac and Android, what loam is used in); where
     it's missing the field shows its first line, as before. */
  .title { flex: 1; resize: none; border: 0; outline: none; background: none; padding: 0; font-size: 28px; font-weight: 700; letter-spacing: -0.02em; line-height: 1.25; overflow: hidden; field-sizing: content; }
  .check { flex: none; width: 22px; height: 22px; margin-top: 6px; padding: 0; border-radius: 50%; border: 1.5px solid var(--c); background: none; display: grid; place-items: center; }
  .check svg { width: 15px; opacity: 0; }
  .check path, .mini-check path { fill: none; stroke: var(--raised); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
  .check.done { background: var(--c); }
  .check.done svg { opacity: 1; }
  .done-note { margin: var(--s1) 0 0 calc(var(--s6) + 38px); font-size: var(--fs-sm); color: var(--ink-3); }
  .offline-note { margin: var(--s1) 0 0 calc(var(--s6) + 38px); font-size: var(--fs-sm); color: var(--ink-2); }
  .dialog :is(button, input, select, textarea):disabled { opacity: 0.5; cursor: not-allowed; }
  .warning { margin: var(--s2) var(--s6) 0 calc(var(--s6) + 38px); padding: var(--s1) var(--s2); border-radius: var(--radius); background: var(--warn-soft); color: var(--warn); font-size: var(--fs-sm); }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; }
  .body { flex: 1; display: flex; flex-direction: column; gap: var(--s4); padding: var(--s5) var(--s6) var(--s5) calc(var(--s6) + 38px); }
  .md { line-height: 1.6; cursor: text; overflow-wrap: anywhere; color: var(--ink); }
  .md :global(:first-child) { margin-top: 0; }
  .md :global(:last-child) { margin-bottom: 0; }
  .md :global(a) { color: var(--accent); }
  .md :global(code) { font: 0.92em var(--mono); background: var(--hover); padding: 1px 4px; border-radius: 3px; }
  .md :global(ul), .md :global(ol) { padding-left: 1.3em; }
  .notes-input { min-height: 160px; resize: vertical; border: 1px solid var(--line); border-radius: var(--radius); padding: var(--s3); background: var(--surface); outline: none; font: var(--fs-md) / 1.55 var(--mono); }
  .notes-input:focus { border-color: var(--accent); }
  .time { display: flex; align-items: center; gap: var(--s2); color: var(--ink-3); }
  .time .small { font-size: var(--fs-xs); }
  .time input { height: 30px; border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); padding: 0 var(--s2); font-family: var(--mono); font-size: var(--fs-sm); color: var(--ink); }
  .tags { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .tag { display: inline-flex; align-items: center; gap: 4px; height: 24px; padding: 0 2px 0 8px; border-radius: 12px; background: var(--hover); font-size: var(--fs-sm); color: var(--ink-2); }
  .tag[data-badge] { background: color-mix(in srgb, var(--b) 16%, transparent); color: var(--ink); }
  .tag button { width: 20px; height: 20px; border: 0; border-radius: 50%; background: none; color: var(--ink-3); line-height: 1; }
  .tag button:hover { background: var(--hover); color: var(--ink); }
  .adders { display: flex; gap: var(--s4); flex-wrap: wrap; }
  .assign { display: flex; align-items: center; gap: var(--s3); }
  .assign select { height: 30px; font-size: var(--fs-sm); }
  .history { margin: calc(-1 * var(--s2)) 0 0; display: flex; flex-wrap: wrap; gap: 2px var(--s4); font-size: var(--fs-sm); color: var(--ink-3); }
  .adders:empty { display: none; }
  .adder { display: inline-flex; align-items: center; gap: 6px; border: 0; background: none; padding: 4px 2px; color: var(--ink-3); border-radius: 4px; }
  .adder:hover { color: var(--ink); }
  .adder kbd { padding: 1px 4px; min-width: 0; border-bottom-width: 1px; }
  .outline { display: flex; flex-direction: column; gap: 2px; }
  .outline h3 { margin: 0 0 var(--s1); }
  .count { letter-spacing: 0; text-transform: none; font-weight: 500; }
  .kid { display: flex; align-items: center; gap: var(--s2); min-height: 28px; }
  .mini-check { flex: none; width: 15px; height: 15px; padding: 0; border-radius: 50%; border: 1.5px solid var(--c); background: none; display: grid; place-items: center; }
  .mini-check svg { width: 11px; opacity: 0; }
  .kid.done .mini-check { background: var(--c); }
  .kid.done .mini-check svg { opacity: 1; }
  .kid-title { flex: 1; min-width: 0; border: 0; background: none; padding: 0; text-align: left; color: var(--ink); overflow-wrap: anywhere; }
  .kid.done .kid-title { color: var(--ink-3); }
  .kid-title:hover { color: var(--accent); }
  .pill { flex: none; padding: 0 5px; border: 1px solid var(--line-strong); border-radius: 8px; font-size: var(--fs-xs); color: var(--ink-2); }
  .sub-input { height: 30px; margin-top: var(--s1); padding: 0 var(--s2); border: 1px dashed var(--line-strong); border-radius: var(--radius); background: none; outline: none; }
  .sub-input:focus { border-style: solid; border-color: var(--accent); background: var(--surface); }
  footer { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s4); border-top: 1px solid var(--line); }
  .meta { font-size: var(--fs-xs); color: var(--ink-3); }
</style>
