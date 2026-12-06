<script lang="ts" module>
  // One highlight in a list of them: an article's highlights view, as the mockup has it (flow:
  // mockups/highlight-notes). Tap the passage and a drawer opens beneath it: your note, Cancel and Save (Ctrl/Cmd+Enter;
  // Esc cancels), then the highlight's other actions in a quiet row. The list says which one is open, so one is at a
  // time. Saved, the note shows beneath the passage on a tint of the reading gold; tap it to edit
  // it, × removes it at once, with Undo. A selection in the passage doesn't open it, so the text can still be copied.
  // What you type and don't save is kept as that highlight's draft while the page is open: by its passage (stateKey),
  // so it stays when the list draws it anew; Save and Cancel end it. A note is kept in loam (ADR 0025). In a read-only
  // library nothing opens: the note shows, and the actions are beneath. Edit
  // passage is the list's to do: in the article, where the passage is (Reader.svelte). One you took out of the
  // daily review says so, with Put back; so does one its source no longer has ("Deleted on Kindle"), kept
  // here, out of the review. A snip says where it is in its episode, a link to that moment, and a note that may be
  // its source's AI's says so till you edit it. Beside the passage, its star: one tap makes it a favorite or takes
  // that back, kept at once, in a read-only library too; filled when it is one, and when it isn't, quiet till the row is
  // pointed at or has the focus (a phone, without hover, always shows it). It never opens the drawer. The Highlights
  // page's Favorites list shows it too, with its document (`source`), and hears of each change (`onchange`). Both
  // lists' keys work on it: the focus on its passage (`PASSAGE`, a read-only one's too), Enter or o open it, n its
  // note, f its star, Esc closes it; each control says its key. The passage and the note show as their source wrote them
  // (lib/markdown's passageHtml): bold, italics, lists and paragraphs, upright in the paper's serif. So a screen
  // reader reads them as such, neither is a button's content: the passage's caret is its button (`.quote`, named by the
  // passage's first words), the note's pen its, and a tap on the text itself does what they do.
  import type { Highlight } from '../lib/highlights';

  /** Where the keys put the focus on a highlight: its passage's button, which opens it, or a read-only one's
   *  passage, to read. */
  export const PASSAGE = '.quote, blockquote[tabindex]';
  import type { Doc } from '../lib/reading';

  const drafts = $state<Record<string, string>>({});
  const tasked = $state<Record<string, boolean>>({}); // made a task of, while the page is open
  // Under prefers-reduced-motion the drawer and the note are there at once (as Column.svelte's fly is).
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

  type Props = {
    h: Highlight;
    doc: Pick<Doc, 'title' | 'author'>; // for a task's title and link
    open: boolean;
    writable: boolean;
    unplaced?: boolean; // the article is shown, and this passage isn't in loam's copy of it
    ontoggle: (open: boolean) => void;
    onshow?: () => void; // take you to the passage in the article; none when it can't be found there
    onedit?: () => void; // edit its passage; none when it can't be found to edit
    onputback?: () => void; // back into the daily review; none unless you took it out
    source?: { title: string; href: string }; // its document, in a list across documents (Favorites)
    onchange?: (now?: Highlight) => void; // a change kept: with the highlight as it is now, when the answer says so
  };
</script>

<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { cubicOut } from 'svelte/easing';
  import { fade, slide } from 'svelte/transition';
  import { board } from '../lib/board.svelte';
  import { span, stateKey, taskOf, type Highlight as Hl } from '../lib/highlights';
  import { brief, passageHtml } from '../lib/markdown';
  import { reading } from '../lib/reading.svelte';
  import { stars } from '../lib/stars.svelte';
  import { store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import ShareLink from './ShareLink.svelte';

  let { h, doc, open, writable, unplaced = false, ontoggle, onshow, onedit, onputback, source, onchange }: Props = $props();

  const id = $props.id();
  const key = $derived(`${h.document_id}:${stateKey(h)}`);
  const passage = $derived(passageHtml(h.content));
  const note = $derived(passageHtml(h.notes));
  let text = $state('');
  let busy = $state(false);
  let deleting = $state(false);
  let quote: HTMLElement | undefined = $state();
  let field: HTMLTextAreaElement | undefined = $state();
  let row: HTMLElement | undefined = $state();
  let item: HTMLElement | undefined = $state();

  // Opened, or still open as the list draws it anew: its draft, else its note, and the focus.
  $effect(() => {
    if (!open) return;
    const focus = untrack(() => {
      text = drafts[key] ?? h.notes;
      deleting = false;
      return !still;
    });
    still = false;
    if (focus) void tick().then(() => field?.focus());
  });

  // Save stays above a phone's keyboard: the visual viewport is what the keyboard leaves of the screen, and the room it
  // takes is the row's scroll margin, so scrolling it into view clears the keyboard too.
  function keep() {
    const vv = window.visualViewport;
    if (!row || !vv) return;
    row.style.scrollMarginBottom = `${Math.max(0, innerHeight - vv.offsetTop - vv.height) + 8}px`;
    row.scrollIntoView({ block: 'nearest' });
  }
  // Only for the keyboard: the visual viewport shorter at the same zoom, while you type. A pinch (the zoom changes) or
  // the address bar coming and going as the page scrolls (it isn't you typing, or it makes room) leaves the scroll alone.
  // staff-engineer: an address bar that shows while you type and scroll still asks it; Save is only brought into view.
  $effect(() => {
    const vv = window.visualViewport;
    if (!open || !vv) return;
    let [height, scale] = [vv.height, vv.scale];
    const resized = () => {
      if (vv.height < height && vv.scale === scale && document.activeElement === field) keep();
      [height, scale] = [vv.height, vv.scale];
    };
    vv.addEventListener('resize', resized);
    return () => vv.removeEventListener('resize', resized);
  });

  // A click that ends a selection made by that press (a drag) is you selecting, not opening; one on a selection that
  // was there already opens it, as the browser lets the selection go. A double-click selects a word: its second click
  // takes back what its first did, so the drawer ends as it was (it shows for that moment, rather than every tap
  // waiting out a double-click's interval); a third, a paragraph's, does nothing. Open again so, its word stays
  // selected: the focus stays on the passage.
  let before = '';
  let still = false; // opened again by a double-click's second click: no focus to the note
  const selected = () => getSelection()?.toString() ?? '';
  const inLink = (e: MouseEvent) => !!(e.target as Element).closest('a');
  function toggle(e: MouseEvent) {
    if (inLink(e)) return; // a link in the passage is followed, not the drawer opened
    if (e.detail === 2) {
      still = !open;
      return ontoggle(!open);
    }
    const now = selected();
    if (e.detail > 2 || (now && now !== before)) return;
    ontoggle(!open);
  }
  /** A tap on the note edits it, as its pen does; a selection made in it (a drag, a double-click) or a link doesn't. */
  function editNote(e: MouseEvent) {
    const now = selected();
    if (busy || inLink(e) || e.detail > 1 || (now && now !== before)) return;
    ontoggle(true);
  }
  function onFieldKey(e: KeyboardEvent) {
    if (e.isComposing) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      cancel();
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void save();
    }
  }
  /** What you've typed, kept unless it's the note as it is. */
  function typed(value: string) {
    if (value === h.notes) delete drafts[key];
    else drafts[key] = value;
  }

  /** Closed, and the focus back on the passage, unless you've opened another meanwhile. */
  function close() {
    const was = open;
    ontoggle(false);
    if (was) quote?.focus();
  }
  function cancel() {
    delete drafts[key];
    close();
  }

  /** An empty note removes it; one unchanged isn't sent. A failure keeps the drawer open, with what you typed. */
  async function save() {
    if (busy) return;
    const notes = text.trim();
    if (notes !== h.notes) {
      busy = true;
      const done = await reading.note(h, notes);
      busy = false;
      if (!done.ok) return void toast(done.message, { tone: 'error' });
      onchange?.();
    }
    delete drafts[key];
    close();
  }

  /** × : the note goes at once, and Undo puts it back. */
  async function clear() {
    const [before, notes] = [h, h.notes];
    busy = true;
    const done = await reading.note(before, '');
    busy = false;
    if (!done.ok) return void toast(done.message, { tone: 'error' });
    onchange?.();
    quote?.focus();
    toast('Note removed', { action: { label: 'Undo', run: () => void restore(before, notes) } });
  }
  async function restore(at: Hl, notes: string) {
    const done = await reading.note(at, notes);
    if (!done.ok) toast(done.message, { tone: 'error' });
    else onchange?.();
  }

  /** Deleted, the focus goes to the next passage, else the one before, else the list, never lost to the page. */
  async function remove() {
    const near = (el: Element | null | undefined) => el?.querySelector<HTMLElement>('.quote');
    const to = near(item?.nextElementSibling) ?? near(item?.previousElementSibling) ?? item?.closest('ul');
    busy = true;
    const done = await reading.remove(h);
    busy = false;
    deleting = false;
    if (!done.ok && done.code !== 'not_found') return void toast(done.message, { tone: 'error' });
    delete drafts[key];
    ontoggle(false);
    to?.focus();
    onchange?.();
  }

  // The library's writability can arrive after the keys put the focus on a passage: the Reader learns it from
  // the reading list's answer, which may come after the document's. The passage is then drawn anew (a read-only
  // blockquote becomes the `.quote` button), and the focus goes with it rather than to the page. Before the DOM changes:
  // after, the element that had it is gone.
  $effect.pre(() => {
    void writable;
    const had = untrack(() => item?.querySelector(PASSAGE));
    if (had && had === document.activeElement) void tick().then(() => item?.querySelector<HTMLElement>(PASSAGE)?.focus());
  });

  /** The star: shown as tapped at once (lib/stars.svelte.ts). */
  const starred = $derived(stars.on(h));
  const star = () => stars.tap(h, (now) => onchange?.(now), (code) => code === 'not_found' && onchange?.()); // gone: the list looks again

  function task() {
    store.create({ horizon: 'week', period_start: board.current('week'), ...taskOf(h, doc) });
    tasked[key] = true;
    toast('Added to This week');
  }
</script>

{#snippet actions()}
  <div class="acts">
    {#if onshow}<button onclick={onshow}>Show in article</button>{/if}
    {#if writable && onedit}<button onclick={onedit}>Edit passage</button>{/if}
    {#if tasked[key]}<span>In This week</span>{:else}<button onclick={task}>Make a task</button>{/if}
    <ShareLink doc={h.document_id} highlight={h.id} />
    {#if writable}
      {#if deleting}
        <span class="confirm">Delete it?
          <button class="danger" onclick={remove} disabled={busy}>Delete</button> <button onclick={() => (deleting = false)}>Keep</button></span>
      {:else}<button onclick={() => (deleting = true)}>Delete</button>{/if}
    {/if}
  </div>
{/snippet}

<li bind:this={item} class:open>
  <div class="head">
    {#if writable}
      <!-- A tap on the passage opens it, as its caret does: the caret is the control, for the keys and a screen reader. -->
      <!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_click_events_have_key_events -->
      <blockquote class="passage passage-md" onpointerdown={() => (before = selected())} onclick={toggle}>{@html passage}</blockquote>
      <button class="quote" bind:this={quote} aria-label={brief(h.content) || 'Open'} aria-expanded={open} aria-controls={open ? `${id}-drawer` : undefined}
        aria-keyshortcuts="Enter o" title="Open (Enter or o)" onclick={() => ontoggle(!open)}><Icon name="caret" size={16} /></button>
    {:else}
      <blockquote class="passage passage-md" tabindex="-1">{@html passage}</blockquote>
    {/if}
    <button class="star" class:on={starred} onclick={star} aria-pressed={starred} aria-label="Favorite"
      aria-keyshortcuts="f" title="Favorite (f)"><Icon name={starred ? 'starred' : 'star'} size={18} /></button>
  </div>
  {#if source}<p class="source"><a href={source.href}>{source.title}</a></p>{/if}

  {#if open}
    <div class="drawer" id="{id}-drawer" transition:slide={{ duration: reduced ? 0 : 220, easing: cubicOut }} onintroend={keep}>
      <textarea bind:this={field} bind:value={text} oninput={(e) => typed(e.currentTarget.value)} onkeydown={onFieldKey}
        rows="3" maxlength="8191" placeholder="Leave a thought…" aria-label="Note"></textarea>
      <div class="row" bind:this={row}>
        <button class="btn quiet" onclick={cancel} aria-keyshortcuts="Escape" title="Cancel (Esc)">Cancel</button>
        <button class="btn save" onclick={save} disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
      </div>
      {@render actions()}
    </div>
  {:else if h.notes}
    <div class="note" in:fade={{ duration: reduced ? 0 : 200, delay: reduced ? 0 : 120 }}>
      {#if writable}
        <button class="pen" onclick={() => ontoggle(true)} disabled={busy} aria-label="Edit note: {brief(h.notes)}"
          aria-keyshortcuts="n" title="Edit the note (n)"><Icon name="pen" size={14} /></button>
        <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
        <div class="text passage-md" onpointerdown={() => (before = selected())} onclick={editNote}>{@html note}</div>
        <button class="clear" onclick={clear} disabled={busy} aria-label="Remove the note"><Icon name="close" size={14} /></button>
      {:else}
        <span class="pen"><Icon name="pen" size={14} /></span>
        <div class="text passage-md">{@html note}</div>
      {/if}
    </div>
  {/if}

  {#if !open && drafts[key] !== undefined}<p class="hint">Draft, not saved yet.</p>{/if}
  {#if unplaced}<p class="hint">Not marked in the text: loam can’t find this passage in its copy.</p>{/if}
  {#if h.notes_maybe_ai && h.notes && !open}<p class="hint">This note may be its source’s AI’s; edit it to make it yours.</p>{/if}
  {#if span(h)}<p class="hint moment">{#if h.reader_url}<a href={h.reader_url} target="_blank" rel="noopener noreferrer" title="Open this moment">▶ {span(h)}</a>{:else}▶ {span(h)}{/if}</p>{/if}
  {#if h.removed_at}<p class="hint removed" title="loam keeps it; it’s out of the daily review">Deleted on {h.removed_from ?? 'its source'}</p>{/if}
  {#if onputback}<p class="hint">Not in review <span class="acts"><button onclick={onputback}>Put back</button></span></p>{/if}
  {#if !writable}{@render actions()}{/if}
</li>

<style>
  /* The gold edge holds the passage, its drawer and its note together; a step deeper while open or pointed at. */
  li { padding-left: var(--s4); box-shadow: inset 3px 0 0 var(--paper-mark-edge); transition: box-shadow 220ms var(--ease); }
  li.open, li:has(.passage:hover, .quote:hover, .quote:focus-visible) { box-shadow: inset 3px 0 0 var(--paper-mark-edge-on); }

  .head { display: flex; align-items: flex-start; gap: var(--s2); }
  blockquote { flex: 1; min-width: 0; margin: 0; line-height: 1.6; }
  /* The star: the note's gold when it's a favorite (your reading's colour), else as quiet as the caret; on
     a pointer that hovers, hidden till the row is pointed at or has the focus. */
  .star { flex: none; display: grid; place-items: center; width: 28px; height: 28px; margin-top: 2px; padding: 0; border: 0;
    border-radius: var(--radius); background: none; color: var(--paper-muted); }
  .star:hover:not(:disabled) { background: var(--hover); color: var(--paper-ink); }
  /* Starred, no hover fill: the gold over --hover falls below 3:1 (contrast.test.ts); the gold on the paper keeps it. */
  .star.on, .star.on:hover:not(:disabled) { background: none; color: var(--paper-accent); }
  .star:disabled { opacity: 0.6; }
  @media (hover: hover) and (pointer: fine) {
    li:not(:hover, :focus-within, .open) .star:not(.on) { opacity: 0; }
  }
  .source { margin: var(--s1) 0 0; font: 500 var(--fs-sm) / 1.4 var(--font); letter-spacing: 0; }
  .source a { color: var(--paper-muted); text-decoration: none; }
  .source a:hover { color: var(--paper-ink); text-decoration: underline; text-underline-offset: 3px; }
  /* The passage opens on a tap as its caret does (the caret is the control); its caret beside it, a finger's size on a
     phone. A selection in it doesn't open it (toggle). */
  .head > .passage:not([tabindex]) { cursor: pointer; -webkit-tap-highlight-color: transparent; }
  .quote { flex: none; display: grid; place-items: center; width: 28px; height: 28px; margin-top: 2px; padding: 0; border: 0;
    border-radius: var(--radius); background: none; color: var(--paper-muted); }
  .quote:hover { background: var(--hover); color: var(--paper-ink); }
  .quote :global(svg) { rotate: 90deg; transition: rotate 220ms var(--ease); }
  li.open .quote :global(svg) { rotate: -90deg; }

  /* The drawer: the note in the page's serif, a size down (16 px or more on a phone, so iOS doesn't zoom into it). */
  .drawer { padding-top: var(--s3); }
  textarea { display: block; width: 100%; min-height: 5.5em; max-height: 50vh; field-sizing: content; resize: vertical;
    padding: var(--s2) var(--s3); border: 1px solid var(--line-strong); border-radius: var(--radius); outline: none;
    background: var(--raised); color: var(--paper-ink); font: 400 var(--read-sm) / 1.5 var(--serif); letter-spacing: 0; }
  @supports (field-sizing: content) { textarea { resize: none; } } /* it grows as you type */
  textarea:focus { border-color: var(--paper-accent); box-shadow: 0 0 0 3px var(--paper-select); }
  textarea::placeholder { color: var(--paper-muted); font-style: italic; }
  .row { display: flex; justify-content: flex-end; gap: var(--s2); margin-top: var(--s2); }
  .row .btn { font: 500 var(--fs-sm) / 1 var(--font); letter-spacing: 0; }
  /* Save in ink, not the app's blue: in the pane, colour is the gold of your reading only. */
  .btn.save, .btn.save:hover { background: var(--paper-ink); border-color: var(--paper-ink); color: var(--paper); }
  .btn.save:hover:not(:disabled) { opacity: 0.88; }

  .acts { display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--s4); font: 500 var(--fs-sm) / 1.4 var(--font); letter-spacing: 0; color: var(--ink-2); }
  .drawer > .acts { margin-top: var(--s3); padding-top: var(--s2); border-top: 1px solid var(--paper-line); }
  li > .acts { margin-top: var(--s2); }
  .acts button { min-height: 28px; border: 0; background: none; padding: 0; color: var(--ink-2); font: inherit; font-weight: 600; }
  .acts button:hover { text-decoration: underline; text-underline-offset: 3px; }
  .acts button:disabled { opacity: 0.6; }
  .acts .danger { color: var(--danger); }
  .confirm { color: var(--paper-ink); }

  .note { display: flex; align-items: flex-start; gap: var(--s2); margin-top: var(--s2); padding: var(--s2) var(--s1) var(--s2) var(--s3);
    border-radius: var(--radius); background: var(--paper-note); font: 400 var(--read-sm) / 1.5 var(--serif); letter-spacing: 0; }
  .pen { flex: none; display: flex; align-items: center; justify-content: center; height: 1.5em; padding: 0; border: 0; background: none;
    color: var(--paper-accent); }
  button.pen { width: 28px; height: 28px; margin: -2px 0; border-radius: var(--radius); }
  button.pen:hover { background: var(--hover); }
  .text { flex: 1; min-width: 0; color: var(--paper-ink); }
  .note:has(button.pen) .text { cursor: text; }
  .clear { flex: none; display: grid; place-items: center; width: 28px; height: 28px; margin: -2px 0; border: 0; border-radius: var(--radius);
    background: none; color: var(--paper-muted); }
  .clear:hover { background: var(--hover); color: var(--paper-ink); }

  .hint { margin: var(--s2) 0 0; font: 400 var(--fs-sm) / 1.4 var(--font); letter-spacing: 0; color: var(--paper-muted); }
  .hint .acts { display: inline-flex; margin-left: var(--s2); }

  /* A finger's targets: 40 px. */
  @media (max-width: 760px) {
    .row .btn { height: 40px; padding: 0 var(--s4); }
    .acts button { min-height: 40px; }
    .clear { width: 40px; height: 40px; margin: -8px -4px -8px 0; }
    button.pen { width: 40px; height: 40px; margin: -8px 0 -8px -8px; }
    .quote { width: 40px; height: 40px; margin: -4px -4px -4px 0; }
    .star { width: 40px; height: 40px; margin: -4px -8px -4px 0; }
  }
</style>
