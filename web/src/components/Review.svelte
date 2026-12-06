<script lang="ts">
  // The daily review (ADR 0031), the Highlights page's Review tab at #/highlights/review: today's set of
  // your highlights, one at a time, on the Reader's paper in its serif: the passage, your note under it (editable in
  // place), the document's title, author and site, its tags. Keep (the primary), More often, Less often, Not again; Open
  // in article and Make a task. An answer moves on to the next, with Undo in a toast for 5 s, as archiving does. Keys
  // (lib/keys.ts's `review` row, in `?`): Enter or k keep, m more often, l less often, x not again, o open in article, n
  // the note, f the star, u undo. The star is beside the passage, as in a document's highlights view: it makes
  // the highlight a favorite or takes that back, kept at once; it isn't an answer, so the card stays and u doesn't take
  // it back. On a phone the card fills the page, the answers a bar at its foot above the tab bar; a left swipe
  // on the card keeps it, by the rules (touch and trackpad, never a mouse's wheel). At the end: Done for today, and
  // One more. loam keeps the set and where you are (lib/review.svelte.ts), so a reload shows the same. The passage and
  // the note show as their source wrote them (lib/markdown's passageHtml), upright; the note's pen edits it, as a
  // tap on the note does.
  import { onMount, tick } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { bind } from '../lib/keys';
  import { taskOf } from '../lib/highlights';
  import { brief, passageHtml } from '../lib/markdown';
  import { axisOf, byline, kindOf, swiped } from '../lib/reading';
  import { reading } from '../lib/reading.svelte';
  import { ANSWERS, current, ending, position, type Answer } from '../lib/review';
  import { reviewing } from '../lib/review.svelte';
  import { stars } from '../lib/stars.svelte';
  import { store } from '../lib/store.svelte';
  import { dismiss, toast, toasts } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  const r = $derived(reviewing.now);
  const card = $derived(current(r));
  const article = $derived(card ? `#/reader/${card.document.id}?h=${card.id}` : '');
  let busy = $state(false);
  let noting = $state(false);
  let note = $state('');
  let keepButton: HTMLButtonElement | undefined = $state();
  let endHeading: HTMLElement | undefined = $state();
  let field: HTMLTextAreaElement | undefined = $state();
  let last: { id: string; toast: number } | null = null; // the answer Undo (and u) takes back while its toast shows

  /** The focus where you are now: on Keep, or on the end. */
  async function land() {
    await tick();
    (keepButton ?? endHeading)?.focus({ preventScroll: true });
  }

  // `resting`: the card under the list, widened from its strip (ListPane): its keys rest.
  let { resting = false }: { resting?: boolean } = $props();
  onMount(() => void reviewing.load().then(land));
  $effect(() => {
    if (resting) return;
    return bind({
      rename: (e) => (e.key === 'Enter' ? void act('keep') : false), // not F2, the row's other key
      selPrev: (e) => (e.key === 'k' ? void act('keep') : false),
      movePicker: () => void act('more'),
      colNext: (e) => (e.key === 'l' ? void act('less') : false),
      done: (e) => (e.key === 'x' ? void act('never') : false),
      open: () => void (article && (location.hash = article)),
      new: () => void (card && startNote()),
      focus: (e) => (e.key === 'f' ? void star() : false), // the board's f, Focus, isn't here
      review: () => undoLast(), // u
    });
  });

  async function act(a: Answer) {
    const c = card;
    if (!c || busy || noting) return;
    busy = true;
    swipe = 0;
    const done = await reviewing.answer(c.id, a);
    busy = false;
    if (!done.ok) return void toast(done.message, { tone: 'error' });
    if (last) dismiss(last.toast);
    last = { id: c.id, toast: toast(ANSWERS.find((x) => x.id === a)!.said, { action: { label: 'Undo', run: () => void undo(c.id) } }) };
    await land();
  }

  async function undo(id: string) {
    if (last?.id === id) last = null;
    const done = await reviewing.undo(id);
    if (!done.ok) toast(done.message, { tone: 'error' });
    await land();
  }
  function undoLast() {
    const l = last;
    if (!l || !toasts.some((t) => t.id === l.toast)) return;
    dismiss(l.toast);
    void undo(l.id);
  }

  async function more() {
    const before = r?.highlights.length ?? 0;
    const done = await reviewing.more();
    if (!done.ok) return void toast(done.message, { tone: 'error' });
    if (done.value.highlights.length === before) toast('Nothing more to review today');
    await land();
  }

  // --- the note, in place ----------------------------------------------------------------------------------------------

  async function startNote() {
    if (!card) return;
    note = card.notes;
    noting = true;
    await tick();
    field?.focus();
  }
  let pressed = ''; // the selection when a press on the note began
  const selected = () => getSelection()?.toString() ?? '';
  /** A tap on the note edits it, as its pen does; a selection made in it (a drag, a double-click) or a link doesn't. */
  function editNote(e: MouseEvent) {
    const now = selected();
    if ((e.target as Element).closest('a') || e.detail > 1 || (now && now !== pressed)) return;
    void startNote();
  }

  async function stopNote() {
    noting = false;
    await land();
  }
  async function saveNote() {
    const c = card;
    if (!c || busy) return;
    const notes = note.trim();
    if (notes !== c.notes) {
      busy = true;
      const done = await reading.note(c, notes);
      busy = false;
      if (!done.ok) return void toast(done.message, { tone: 'error' });
      reviewing.noted(c.id, notes);
    }
    await stopNote();
  }
  function onNoteKey(e: KeyboardEvent) {
    if (e.isComposing) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      void stopNote();
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void saveNote();
    }
  }

  function task() {
    if (!card) return;
    store.create({ horizon: 'week', period_start: board.current('week'), ...taskOf(card, card.document) });
    toast('Added to This week');
  }

  // --- the star: not an answer; shown as tapped at once (lib/stars.svelte.ts) -----------------------------------

  const starred = $derived(card ? stars.on(card) : false);
  function star() {
    const c = card;
    if (c && !noting) void stars.tap(c, (now) => reviewing.starred(c.id, now.favorite));
  }

  // --- a left swipe keeps it (the gesture rules) --------------------------------------------------------------------

  const QUIET = 150; // ms without a wheel event: the trackpad gesture is over
  let swipe = $state(0); // how far the card is drawn aside
  let gesture = $state<{ width: number; x: number; y: number; dx: number; dy: number; axis: 'x' | 'y' | null } | null>(null);
  let quiet: ReturnType<typeof setTimeout> | undefined;

  function track(dx: number, dy: number) {
    if (!gesture) return;
    Object.assign(gesture, { dx, dy, axis: gesture.axis ?? axisOf(dx, dy) });
    if (gesture.axis === 'x') swipe = swiped(dx, gesture.width).offset;
  }
  function release() {
    const g = gesture;
    gesture = null;
    if (g?.axis === 'x' && swiped(g.dx, g.width).archives) void act('keep'); // past an archiving swipe's 30%
    else swipe = 0;
  }
  function press(e: PointerEvent) {
    if (e.isPrimary && e.pointerType !== 'mouse' && !noting) {
      gesture = { width: (e.currentTarget as HTMLElement).offsetWidth, x: e.clientX, y: e.clientY, dx: 0, dy: 0, axis: null };
    }
  }
  const drag = (e: PointerEvent) => void (e.isPrimary && gesture && track(e.clientX - gesture.x, e.clientY - gesture.y));
  const lift = (e: PointerEvent) => void (e.isPrimary && gesture && release());
  const cancel = (e: PointerEvent) => void (e.isPrimary && ((gesture = null), (swipe = 0)));
  function wheel(e: WheelEvent) {
    if (e.shiftKey || e.ctrlKey || e.deltaMode || noting) return; // a mouse's wheel, a pinch: never a swipe
    gesture ??= { width: (e.currentTarget as HTMLElement).offsetWidth, x: 0, y: 0, dx: 0, dy: 0, axis: null };
    track(gesture.dx - e.deltaX, gesture.dy - e.deltaY);
    if (gesture?.axis === 'x') e.preventDefault();
    clearTimeout(quiet);
    quiet = setTimeout(release, QUIET);
  }
</script>

<section class="review" aria-labelledby="review-h">
  <h2 id="review-h" class="sr">Today’s review</h2>
  {#if !r}
    <p class="quiet">{#if reviewing.failed}Couldn’t load today’s review. <button class="link" onclick={() => reviewing.load()}>Try again</button>{:else}Loading…{/if}</p>
  {:else if card}
    <div class="stage">
      <p class="where" aria-live="polite"><span class="sr">Highlight </span>{position(r, card)}</p>
      <!-- A swipe is a shortcut for Keep, which is a button below: the card itself takes no other input. -->
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <article class="card" class:held={!!gesture} style:translate={swipe ? `${swipe}px` : undefined}
        onpointerdown={press} onpointermove={drag} onpointerup={lift} onpointercancel={cancel} onwheel={wheel}>
        <div class="head">
          <blockquote class="passage-md">{@html passageHtml(card.content)}</blockquote>
          <button class="star" class:on={starred} onclick={star} aria-pressed={starred} aria-label="Favorite" aria-keyshortcuts="f">
            <Icon name={starred ? 'starred' : 'star'} size={20} /></button>
        </div>
        {#if noting}
          <textarea bind:this={field} bind:value={note} onkeydown={onNoteKey} rows="3" maxlength="8191" placeholder="Leave a thought…" aria-label="Note"></textarea>
          <div class="row">
            <button class="btn quiet" onclick={stopNote}>Cancel</button>
            <button class="btn save" onclick={saveNote} disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
          </div>
        {:else if card.notes}
          <div class="note">
            <button class="pen" onclick={startNote} aria-label="Edit note: {brief(card.notes)}" aria-keyshortcuts="n" title="Edit the note (n)"><Icon name="pen" size={14} /></button>
            <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
            <div class="text passage-md" onpointerdown={() => (pressed = selected())} onclick={editNote}>{@html passageHtml(card.notes)}</div>
          </div>
        {:else}
          <button class="add" onclick={startNote} aria-keyshortcuts="n">Add a note</button>
        {/if}
        <p class="source"><span class="title">{card.document.title}</span>{#if byline(card.document)}{' · '}{byline(card.document)}{/if}</p>
        {#if card.tags.length}<ul class="tags" aria-label="Tags">{#each card.tags as t (t)}<li>{t}</li>{/each}</ul>{/if}
        <p class="links">
          <a href={article} aria-keyshortcuts="o">{`Open in ${{ article: 'article', book: 'book', podcast: 'episode' }[kindOf(card.document)]}`}</a>
          <button onclick={task}>Make a task</button>
        </p>
      </article>
    </div>
    <div class="answers" role="group" aria-label="Your answer">
      <button class="btn primary" bind:this={keepButton} onclick={() => act('keep')} disabled={busy || noting} aria-keyshortcuts="Enter k">Keep</button>
      {#each ANSWERS.slice(1) as a (a.id)}
        <button class="btn" onclick={() => act(a.id)} disabled={busy || noting} aria-keyshortcuts={a.key}>{a.label}</button>
      {/each}
    </div>
  {:else}
    <div class="end">
      {#if r.highlights.length}
        <h2 tabindex="-1" bind:this={endHeading}>Done for today</h2>
        <p>{ending(r)}</p>
        <button class="btn" onclick={more}>One more</button>
      {:else}
        <h2 tabindex="-1" bind:this={endHeading}>Nothing to review yet</h2>
        <p>Your highlights come back here, a few each day, once they’re a week old.</p>
      {/if}
    </div>
  {/if}
</section>

<style>
  /* The Reader's paper and serif (app.css's tokens), the article's column; its labels in the pane's DM Sans (--font). */
  /* Over the article's page, as its highlights view is (Reader.svelte), which is inert beneath it. */
  .review { position: absolute; inset: 0; z-index: 2; display: flex; flex-direction: column; overflow-y: auto; overflow-x: hidden; background: var(--paper); }
  .stage, .end { width: 100%; max-width: 700px; margin: 0 auto; padding: 72px var(--s6) var(--s5); }
  .where { margin: 0 0 var(--s4); font: 600 var(--fs-xs) / 1 var(--font); letter-spacing: 0.12em; text-transform: uppercase; color: var(--paper-muted); }
  .card { padding-left: var(--s4); box-shadow: inset 3px 0 0 var(--paper-mark-edge); font: 400 var(--read-fs) / 1.6 var(--serif); letter-spacing: -0.01em;
    touch-action: pan-y; touch-action: pan-y pinch-zoom; transition: translate 200ms var(--ease); }
  .card.held { transition: none; }
  .head { display: flex; align-items: flex-start; gap: var(--s2); }
  blockquote { flex: 1; min-width: 0; margin: 0; overflow-wrap: anywhere; }
  /* The star, as a document's highlights view has it (HighlightItem), always shown: the card is one highlight. */
  .star { flex: none; display: grid; place-items: center; width: 32px; height: 32px; margin-top: 2px; padding: 0; border: 0;
    border-radius: var(--radius); background: none; color: var(--paper-muted); }
  .star:hover { background: var(--hover); color: var(--paper-ink); }
  .star.on, .star.on:hover { background: none; color: var(--paper-accent); } /* no hover fill under the gold: 3:1 (contrast.test.ts) */
  .note, .add { display: block; width: 100%; margin: var(--s3) 0 0; padding: var(--s2) var(--s3); border: 0; border-radius: var(--radius); text-align: left;
    font: 400 var(--read-sm) / 1.5 var(--serif); letter-spacing: 0; overflow-wrap: anywhere; cursor: text; }
  /* The note, as a document's highlights view has it (HighlightItem): its pen the control, beside it. */
  .note { display: flex; align-items: flex-start; gap: var(--s2); padding-left: var(--s1); background: var(--paper-note); color: var(--paper-ink); }
  .pen { flex: none; display: grid; place-items: center; width: 28px; height: 28px; margin: -2px 0; padding: 0; border: 0; border-radius: var(--radius);
    background: none; color: var(--paper-accent); }
  .pen:hover { background: var(--hover); }
  .text { flex: 1; min-width: 0; }
  .add { background: none; padding-left: 0; color: var(--paper-muted); font-style: italic; }
  .add:hover { color: var(--paper-ink); }
  textarea { display: block; width: 100%; min-height: 5.5em; margin-top: var(--s3); padding: var(--s2) var(--s3); border: 1px solid var(--line-strong);
    border-radius: var(--radius); outline: none; background: var(--raised); color: var(--paper-ink); font: 400 var(--read-sm) / 1.5 var(--serif);
    letter-spacing: 0; resize: vertical; }
  textarea:focus { border-color: var(--paper-accent); box-shadow: 0 0 0 3px var(--paper-select); }
  .row { display: flex; justify-content: flex-end; gap: var(--s2); margin-top: var(--s2); }
  .row .btn { font: 500 var(--fs-sm) / 1 var(--font); }
  .btn.save, .btn.save:hover { background: var(--paper-ink); border-color: var(--paper-ink); color: var(--paper); }
  .source { margin: var(--s4) 0 0; font: 400 var(--fs-md) / 1.4 var(--font); letter-spacing: 0; color: var(--paper-muted); overflow-wrap: anywhere; }
  .title { color: var(--paper-ink); font-weight: 600; }
  .tags { display: flex; flex-wrap: wrap; gap: var(--s1); margin: var(--s2) 0 0; padding: 0; list-style: none; font: 400 var(--fs-xs) / 1.5 var(--font); letter-spacing: 0; }
  .tags li { padding: 0 5px; border: 1px solid var(--paper-line); border-radius: var(--radius); }
  .links { display: flex; flex-wrap: wrap; gap: 0 var(--s4); margin: var(--s3) 0 0; font: 600 var(--fs-sm) / 1.4 var(--font); letter-spacing: 0; }
  .links a, .links button { min-height: 28px; display: inline-flex; align-items: center; padding: 0; border: 0; background: none; color: var(--ink-2);
    font: inherit; text-decoration: none; }
  .links a:hover, .links button:hover { text-decoration: underline; text-underline-offset: 3px; }
  /* The answers: Keep in ink, the one filled button (gold is your reading's only); the rest quiet ones beside it. */
  .answers { display: flex; flex-wrap: wrap; gap: var(--s2); width: 100%; max-width: 700px; margin: 0 auto; padding: 0 var(--s6) var(--s6);
    font: 500 var(--fs-sm) / 1.2 var(--font); }
  .answers .btn { font: inherit; }
  .answers .primary, .answers .primary:hover { background: var(--paper-ink); border-color: var(--paper-ink); color: var(--paper); }
  .answers .primary:hover:not(:disabled) { opacity: 0.88; }
  .end h2 { margin: 0 0 var(--s3); font: 500 var(--read-h2) / 1.25 var(--serif); letter-spacing: -0.015em; }
  .end h2:focus { outline: none; } /* focused in code: where you are, not a control */
  .end p { margin: 0 0 var(--s4); font: 400 var(--read-sm) / 1.5 var(--serif); font-size: calc(var(--read-fs) * 0.85); color: var(--paper-ink); }
  .end .btn { font: 500 var(--fs-sm) / 1 var(--font); }
  .quiet { margin: 30vh auto 0; color: var(--paper-muted); font: italic 400 var(--fs-md) / 1.4 var(--font); }
  .link { border: 0; background: none; padding: 0; color: inherit; text-decoration: underline; font: inherit; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

  /* A phone: the card fills the page, the answers a bar at its foot (the pane ends above the tab bar), four across, a
     finger's size; the toasts rise above it. */
  @media (max-width: 760px) {
    .stage, .end { padding: 56px var(--s4) var(--s4); }
    .stage { flex: 1; }
    .answers { position: sticky; bottom: 0; display: grid; grid-template-columns: repeat(4, 1fr); gap: var(--s1); max-width: none;
      padding: var(--s2) var(--s4); border-top: 1px solid var(--paper-line); background: var(--paper); }
    .answers .btn { justify-content: center; min-height: 44px; height: auto; padding: var(--s1); white-space: normal; text-align: center; }
    .links a, .links button { min-height: 40px; }
    .star { width: 40px; height: 40px; margin: -4px -8px -4px 0; }
    .pen { width: 40px; height: 40px; margin: -8px 0; }
    :global(body:has(.review .answers) .toasts) { bottom: calc(var(--tabbar-h) + 76px); }
  }
</style>
