<script lang="ts" module>
  import { api, HttpError } from '../lib/api';
  import { archiveSaid, type Conversation } from '../lib/chat';
  import { toast } from '../lib/toasts.svelte';

  type Archivable = Pick<Conversation, 'id' | 'title' | 'turn' | 'archived_at'>;

  /** Archive or unarchive these chats, the open chat's header and the list alike, then `after` (the list loaded
   *  again), with Undo for 10 s, which puts each back as it was. One gone meanwhile: nothing changes (all or nothing),
   *  the list is loaded again and the toast says so. Whether it went. */
  export async function archiveChats(chats: Archivable[], archived: boolean, after: () => Promise<unknown>): Promise<boolean> {
    const gone = chats.length === 1 ? 'That chat is gone; the list is up to date' : 'Some of those chats are gone; the list is up to date';
    const send = async (changes: { id: string; archived: boolean }[]) => {
      try {
        await api.patch('/chat/conversations', { changes });
        return true;
      } catch (err) {
        if (err instanceof HttpError && err.status === 404) toast(gone, { tone: 'error' });
        else toast(err instanceof HttpError ? err.message : 'Couldn’t change that', { tone: 'error' });
        return false;
      } finally {
        await after();
      }
    };
    const was = chats.map((c) => ({ id: c.id, archived: c.archived_at !== null }));
    if (!(await send(chats.map((c) => ({ id: c.id, archived }))))) return false;
    toast(archiveSaid(chats, archived), { ms: 10_000, action: { label: 'Undo', run: () => void send(was) } });
    return true;
  }
</script>

<script lang="ts">
  // The Chat page's list: your chats, newest activity first, each its title, its agent, the private marker
  // and its turn's state, in sections (ADR 0020's amendment): Ungrouped first, then your groups in the server's
  // order, by their newest chat. With no group the list is Ungrouped alone, headless and whole, as before groups; with
  // groups each section has a header (h2, a button that collapses it), shows its 5 newest, then More (N), which shows
  // the rest in place and becomes Less; an empty group says "No chats". Each section's state is remembered on the device
  // (lib/chat's SECTIONS_KEY): closed, open or all; on a phone a group starts closed and Ungrouped open. The open chat's
  // row always shows in its section. Then each section's Archived (N), its archived chats, loaded when you open it and
  // again whenever the list is, newest first, each with its turn's marker too (a reply can still land in one).
  // Each row has a menu (its ⋯, or a right-click): Archive or Unarchive, Move to group…, Rename in the row, Delete,
  // Select. A group's header has one too: New chat in this group, Rename, Delete (its chats go to Ungrouped). Several
  // at once: a checkbox per row, out of view and out of the tab order until something is selected (⋯ → Select, or a
  // pointed-at row's box where there's a hover), then on every row; Shift+click ticks the range over the rows showing.
  // A bar at the list's foot archives, moves or deletes them; Esc clears, Delete asks to delete them, or the focused row.
  import { tick, untrack } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { DELETE_MAX, deleteAsked, groupDeleteAsked, levelWords, moveSaid, pick, prune, readSections, sections, SECTIONS_KEY, type Group, type Listed,
    type Remembered, type Section } from '../lib/chat';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import Icon from './Icon.svelte';
  import MoveDialog from './MoveDialog.svelte';

  let { list, groups, archived, current, nav = $bindable(), selected = $bindable(0), onchanged }: {
    list: Conversation[] | null; groups: Group[];
    /** How many of Ungrouped's chats are archived: its Archived (N). */
    archived: number;
    current: string | null; nav?: HTMLElement;
    /** How many are selected: the page hides its + meanwhile, which would cover the bar on a phone. */
    selected?: number;
    /** These chats changed (`deleted`: are gone): the page loads the list again, and the open chat. */
    onchanged: (ids: string[], deleted?: boolean) => Promise<unknown>;
  } = $props();
  const phone = new MediaQuery('(max-width: 760px)', false); // the page's phone query
  let remembered = $state<Remembered>(stored());
  let showing = $state<Record<string, boolean>>({}); // each section's Archived, open or not: not remembered, it's for now and then
  let rows = $state<Record<string, Conversation[] | null>>({}); // each section's archived chats, once fetched
  let picked = $state<string[]>([]);
  let anchor: string | null = null; // the last one ticked, where Shift+click's range starts
  // A row's menu (`id` its chat's) or a group's (`id` "group:<id>").
  let menu = $state<{ id: string; x: number; y: number; end: boolean; from: HTMLElement | null } | null>(null);
  let menuEl = $state<HTMLElement>();
  let pos = $state({ left: -9999, top: -9999 }); // measured before it shows
  let renaming = $state<{ id: string; title: string } | null>(null);
  let naming = $state<{ id: number; name: string } | null>(null); // a group renamed in its header
  let confirming = $state<(() => void) | null>(null); // what the confirmation confirms, while it's open
  // What it says: kept after it closes, so the dialog stays mounted and closes itself, giving the focus back.
  let asked = $state(deleteAsked([{ title: '' }]));
  let moving = $state<Conversation[] | null>(null); // the chats Move to group is for, while its dialog is open
  let busy = $state(false);

  const secs = $derived(sections(list ?? [], groups, archived, remembered, phone.current, current));
  const open = (s: Section) => !s.headed || s.state !== 'closed'; // its More and Archived show
  const shown = $derived(secs.flatMap((s) => [...s.rows, ...(open(s) && showing[s.key] ? (rows[s.key] ?? []) : [])]));
  const byId = $derived(new Map(shown.map((c) => [c.id, c])));
  const chosen = $derived(picked.map((id) => byId.get(id)).filter((c) => !!c));
  const selecting = $derived(picked.length > 0);
  const allArchived = $derived(chosen.length > 0 && chosen.every((c) => c.archived_at !== null));
  const menuChat = $derived(menu ? byId.get(menu.id) : undefined);
  const menuGroup = $derived(menu ? groups.find((g) => menu?.id === `group:${g.id}`) : undefined);
  $effect(() => void (selected = picked.length));

  function stored(): Remembered {
    try {
      return readSections(localStorage);
    } catch {
      return {}; // no storage here: the defaults
    }
  }

  function save() {
    try {
      localStorage.setItem(SECTIONS_KEY, JSON.stringify(remembered));
    } catch {
      // staff-engineer: no storage (a private window's quota): the sections still open and close, for this visit.
    }
  }

  function remember(key: string, state: Section['state']) {
    remembered = { ...remembered, [key]: state };
    save();
  }

  // The keys of groups no longer there go, once the list (which has the groups) has loaded.
  $effect(() => {
    if (list === null) return;
    const was = untrack(() => remembered), kept = prune(was, groups);
    if (Object.keys(kept).length !== Object.keys(was).length) {
      remembered = kept;
      save();
    }
  });

  async function load(key: string) {
    try {
      const got = await api.get<Listed>(`/chat/conversations?archived=true&group=${key}`);
      rows = { ...rows, [key]: got.conversations };
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) showing = { ...showing, [key]: false }; // its group is gone
      else toast(err instanceof HttpError ? err.message : 'Couldn’t load your archived chats', { tone: 'error' });
    }
  }

  function toggleArchived(key: string) {
    showing = { ...showing, [key]: !showing[key] };
    if (showing[key]) void load(key);
  }

  // Each load of the list (a new array) loads the open Archived again: one archived, unarchived or moved, a reply
  // landing in one.
  $effect(() => {
    void list;
    untrack(() => {
      for (const [key, on] of Object.entries(showing)) if (on) void load(key);
    });
  });

  // A selected chat that no longer shows (deleted, archived or moved away, its section collapsed) leaves the selection.
  $effect(() => {
    const ids = new Set(shown.map((c) => c.id));
    const kept = untrack(() => picked).filter((id) => ids.has(id));
    if (kept.length !== untrack(() => picked).length) picked = kept;
  });

  /** Ask before deleting these: the one confirmation, naming the chat or how many. */
  function ask(ids: string[]) {
    asked = deleteAsked(ids.map((id) => byId.get(id) ?? { title: 'this chat' }));
    confirming = () => remove(ids);
  }

  const links = () => [...(nav?.querySelectorAll<HTMLElement>('a.row') ?? [])];
  const indexOf = (id: string) => shown.findIndex((c) => c.id === id);

  /** After an archive, a move or a delete, the focus goes to the row now in that place, or the last, or the list. */
  async function focusAt(i: number) {
    await tick();
    const all = links();
    (all[Math.min(i, all.length - 1)] ?? nav)?.focus();
  }

  // --- the menus ----------------------------------------------------------------------------------------------------

  /** From its ⋯ (a click or the keyboard), at its row, under the button; from a right-click, at the pointer. */
  function openMenu(id: string, from: HTMLElement | null, at?: { x: number; y: number }) {
    const r = from?.getBoundingClientRect();
    menu = at ? { id, ...at, end: false, from } : { id, x: r?.right ?? 0, y: r?.bottom ?? 0, end: true, from };
    pos = { left: -9999, top: -9999 };
    void tick().then(() => {
      if (!menu || !menuEl) return;
      const w = menuEl.offsetWidth, h = menuEl.offsetHeight;
      const left = menu.end ? menu.x - w : menu.x;
      const top = menu.y + h > innerHeight - 8 ? Math.max(8, menu.y - h - (r?.height ?? 0)) : menu.y; // above when it would overflow
      pos = { left: Math.min(Math.max(8, left), innerWidth - w - 8), top };
      return tick(); // in its place before it takes the focus
    }).then(() => menuEl?.querySelector<HTMLElement>('[role=menuitem]')?.focus());
  }

  function closeMenu(refocus: boolean) {
    const from = menu?.from;
    menu = null;
    if (refocus) from?.focus();
  }

  /** Close first, then act on the row or the group it was for (read before: closed, the menu is for nothing). */
  function act(fn: (c: Conversation) => unknown) {
    const c = menuChat;
    closeMenu(false);
    if (c) fn(c);
  }
  function actOnGroup(fn: (g: Group) => unknown) {
    const g = menuGroup;
    closeMenu(false);
    if (g) fn(g);
  }

  /** Close it, the focus back on its ⋯, then act: for a dialog, which gives the focus back to what had it when it
   *  opened, and the menu's item it was on is gone by then. */
  function asking<T>(it: T | undefined, fn: (x: T) => unknown) {
    closeMenu(true);
    if (it) fn(it);
  }

  function menuKeys(e: KeyboardEvent) {
    const items = [...(menuEl?.querySelectorAll<HTMLElement>('[role=menuitem]') ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    const to = (j: number) => items[(j + items.length) % items.length]?.focus();
    if (e.key === 'ArrowDown') to(i + 1);
    else if (e.key === 'ArrowUp') to(i - 1);
    else if (e.key === 'Home') to(0);
    else if (e.key === 'End') to(items.length - 1);
    else if (e.key === 'Escape' || e.key === 'Tab') closeMenu(true);
    else return;
    e.preventDefault();
    e.stopPropagation(); // the page's keys (a phone's widened list folds on Esc) wait until the menu is closed
  }

  // --- what a row or the bar does -------------------------------------------------------------------------------------

  async function archive(chats: Conversation[], to: boolean) {
    if (busy || !chats.length) return;
    busy = true;
    const at = Math.min(...chats.map((c) => indexOf(c.id)));
    try {
      if (await archiveChats(chats, to, () => onchanged(chats.map((c) => c.id)))) {
        picked = [];
        await focusAt(at);
      }
    } finally {
      busy = false;
    }
  }

  /** Move these chats, all or nothing: a chat or the group gone meanwhile changes nothing, and the list is loaded
   *  again either way. Whether it went. */
  async function send(changes: { id: string; group_id: number | null }[]): Promise<boolean> {
    try {
      await api.patch('/chat/conversations', { changes });
      return true;
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) {
        toast(changes.length === 1 ? 'That chat or that group is gone; the list is up to date'
          : 'Some of those chats or that group are gone; the list is up to date', { tone: 'error' });
      } else toast(err instanceof HttpError ? err.message : 'Couldn’t move that', { tone: 'error' });
      return false;
    } finally {
      await onchanged(changes.map((c) => c.id));
    }
  }

  /** The chats Move to group is for go to `group` (null: Ungrouped), with Undo for 10 s, which puts each back in its
   *  own group in one call. `made`: the dialog's New group… made it for this move. */
  async function moveTo(group: Group | null, made = false, chats = moving) {
    moving = null;
    if (!chats?.length) return;
    if (busy) {
      toast('The last change is still being saved: move them again in a moment', { tone: 'error' }); // never dropped unsaid
      return;
    }
    busy = true;
    const at = Math.min(...chats.map((c) => indexOf(c.id)).filter((i) => i >= 0));
    const was = chats.map((c) => ({ id: c.id, group_id: c.group_id }));
    try {
      if (await send(chats.map((c) => ({ id: c.id, group_id: group?.id ?? null })))) {
        picked = [];
        toast(moveSaid(chats, group?.name ?? null), { ms: 10_000, action: { label: 'Undo', run: () => void undo(was, made ? group : null) } });
        await focusAt(Number.isFinite(at) ? at : 0);
      }
    } finally {
      busy = false;
    }
  }

  /** Undo a move: the move back first; then, for a group the move made, the list loaded again says whether anything is
   *  in it (another tab may have moved a chat there meanwhile), and only an empty one is deleted. Two calls: should the
   *  second fail, an empty group is all that's left, which its menu deletes. */
  async function undo(was: { id: string; group_id: number | null }[], made: Group | null) {
    if (!(await send(was)) || !made) return;
    const g = groups.find((x) => x.id === made.id);
    if (!g || g.archived > 0 || (list ?? []).some((c) => c.group_id === made.id)) return;
    try {
      await api.del(`/chat/groups/${made.id}`);
    } catch {
      return; // it stays, empty
    }
    await onchanged([]);
  }

  /** "New group…": the group, then the move; why not (a name another group has), said in the dialog. The chats are
   *  the dialog's when it was asked, and it can't be cancelled meanwhile (MoveDialog): a group made for nothing would be
   *  left empty. */
  async function makeAndMove(name: string): Promise<string | null> {
    const chats = moving;
    let made: Group;
    try {
      made = await api.post<Group>('/chat/groups', { name });
    } catch (err) {
      return err instanceof HttpError ? err.message : 'Couldn’t make that group';
    }
    await moveTo(made, true, chats);
    return null;
  }

  function select(id: string) {
    if (!picked.includes(id)) picked = pick(picked, shown.map((c) => c.id), anchor, id, true, false);
    anchor = id;
    void tick().then(() => nav?.querySelector<HTMLInputElement>(`input.pick[data-id="${id}"]`)?.focus());
  }

  function ticked(c: Conversation, e: MouseEvent) {
    const on = (e.currentTarget as HTMLInputElement).checked;
    picked = pick(picked, shown.map((x) => x.id), anchor, c.id, on, e.shiftKey);
    anchor = c.id;
  }

  /** Esc: the selection goes; a checkbox that had the focus hides with it, so its row's link takes it. */
  function clear() {
    const at = document.activeElement as HTMLElement | null;
    const row = at?.matches('input.pick') ? at.closest('li')?.querySelector<HTMLElement>('a.row') : null;
    picked = [];
    anchor = null;
    if (row) void tick().then(() => row.focus());
  }

  async function remove(ids: string[]) {
    confirming = null;
    if (busy) return;
    busy = true;
    const at = Math.min(...ids.map(indexOf).filter((i) => i >= 0));
    let done = false;
    try {
      await api.post('/chat/conversations/delete', { ids });
      done = true;
      toast(ids.length === 1 ? `Deleted “${byId.get(ids[0])?.title ?? 'the chat'}”` : `Deleted ${ids.length} chats`);
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t delete that', { tone: 'error' });
    } finally {
      busy = false;
    }
    if (done) picked = picked.filter((id) => !ids.includes(id));
    await onchanged(ids, done);
    if (done) await focusAt(Number.isFinite(at) ? at : 0);
  }

  function startRename(c: Conversation) {
    renaming = { id: c.id, title: c.title };
    void tick().then(() => nav?.querySelector<HTMLInputElement>('input.title-box')?.select());
  }

  async function saveRename(e: SubmitEvent) {
    e.preventDefault();
    const r = renaming, title = renaming?.title.trim();
    if (!r || !title) return;
    try {
      await api.patch(`/chat/conversations/${r.id}`, { title });
      await onchanged([r.id]);
      stopRename(r.id);
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t rename this chat', { tone: 'error' });
    }
  }

  function stopRename(id: string) {
    renaming = null;
    void tick().then(() => nav?.querySelector<HTMLElement>(`a.row[data-id="${id}"]`)?.focus());
  }

  // --- what a group's menu does ---------------------------------------------------------------------------------------

  function startNaming(g: Group) {
    naming = { id: g.id, name: g.name };
    void tick().then(() => nav?.querySelector<HTMLInputElement>('input.group-box')?.select());
  }

  async function saveName(e: SubmitEvent) {
    e.preventDefault();
    const n = naming, name = naming?.name.trim();
    if (!n || !name) return;
    try {
      await api.patch(`/chat/groups/${n.id}`, { name });
      await onchanged([]);
      stopNaming(n.id);
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t rename this group', { tone: 'error' });
      if (err instanceof HttpError && err.status === 404) {
        naming = null;
        await onchanged([]);
      }
    }
  }

  function stopNaming(id: number) {
    naming = null;
    void tick().then(() => nav?.querySelector<HTMLElement>(`#chat-section-${id} button.toggle`)?.focus());
  }

  /** Ask before deleting a group: its chats, archived ones too, move to Ungrouped; none is deleted. No undo: it
   *  would need a new group, under a new id. */
  function askGroup(g: Group) {
    asked = groupDeleteAsked(g.name, (list ?? []).filter((c) => c.group_id === g.id).length + g.archived);
    confirming = () => void removeGroup(g);
  }

  async function removeGroup(g: Group) {
    confirming = null;
    const after = secs.slice(secs.findIndex((s) => s.key === String(g.id)) + 1).map((s) => s.key); // the sections below it
    try {
      await api.del(`/chat/groups/${g.id}`);
      toast(`Deleted the group “${g.name}”`);
    } catch (err) {
      toast(err instanceof HttpError && err.status === 404 ? 'That group is gone; the list is up to date'
        : err instanceof HttpError ? err.message : 'Couldn’t delete that group', { tone: 'error' });
    }
    await onchanged([]);
    await tick();
    // Its header, and the ⋯ that had the focus, are gone: the next section's header takes it, else the list.
    const next = after.map((k) => nav?.querySelector<HTMLElement>(`#chat-section-${k} button.toggle`)).find((b) => !!b);
    (next ?? nav)?.focus();
  }

  /** The list's keys, only while the focus is in it, never in a field: Esc clears the selection; Delete or
   *  Backspace asks to delete it, or with nothing selected the row the focus is on. */
  function keys(e: KeyboardEvent) {
    const t = e.target as HTMLElement;
    if (e.ctrlKey || e.metaKey || e.altKey || (t.matches('input, textarea') && !t.matches('input.pick'))) return;
    if (e.key === 'Escape' && selecting) clear();
    else if (e.key === 'Delete' || e.key === 'Backspace') {
      const row = t.closest('li')?.querySelector<HTMLElement>('a.row')?.dataset.id;
      const ids = selecting ? picked : row ? [row] : [];
      if (!ids.length) return;
      // More than the bar's Delete takes: said aloud (the toasts are a live region), not silently ignored.
      if (ids.length > DELETE_MAX) toast(`Delete at most ${DELETE_MAX} at once`, { tone: 'error' });
      else ask(ids);
    } else return;
    e.preventDefault();
    e.stopPropagation();
  }
</script>

<!-- A press outside closes the menu; not on its own ⋯, whose click closes it (it would open again). -->
<!-- The menu closes on a resize or a scroll anywhere (the list's own scroller too: scroll events don't bubble, so this
     hears them on their way down), as it would sit off its row; the focus, if it was in it, back on its ⋯. -->
<svelte:window onpointerdown={(e) => menu && !menuEl?.contains(e.target as Node) && !menu.from?.contains(e.target as Node) && closeMenu(false)}
  onresize={() => menu && closeMenu(!!menuEl?.contains(document.activeElement))}
  onscrollcapture={(e) => menu && !menuEl?.contains(e.target as Node) && closeMenu(!!menuEl?.contains(document.activeElement))} />

{#snippet row(c: Conversation)}
  {@const on = current === c.id}
  {@const isPicked = picked.includes(c.id)}
  <li class:picked={isPicked} oncontextmenu={(e) => { e.preventDefault(); openMenu(c.id, e.currentTarget.querySelector('button.dots'), { x: e.clientX, y: e.clientY }); }}>
    <input type="checkbox" class="pick" data-id={c.id} tabindex={selecting ? 0 : -1} aria-label="Select “{c.title}”" checked={isPicked}
           onclick={(e) => ticked(c, e)} />
    {#if renaming?.id === c.id}
      <form class="rename" onsubmit={saveRename}>
        <input class="input title-box" bind:value={renaming.title} maxlength="80" aria-label="Chat title"
               onkeydown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); stopRename(c.id); } }} />
      </form>
    {:else}
      <a class="row" data-id={c.id} href="#/chat/{c.id}" class:on aria-current={on ? 'page' : undefined}>
        <span class="title">{c.title}</span>
        <span class="meta muted">@{c.agent}{#if levelWords(c)}{` · ${levelWords(c)}`}{/if}
          {#if c.turn === 'failed'}<span class="bad"> · failed</span>{:else if c.turn}<span class="live"> · {c.turn === 'waiting' ? 'waiting' : 'working'}</span>{/if}</span>
      </a>
    {/if}
    <button class="dots" type="button" aria-label="Actions for “{c.title}”" aria-haspopup="menu" aria-expanded={menu?.id === c.id}
            onclick={(e) => (menu?.id === c.id ? closeMenu(false) : openMenu(c.id, e.currentTarget))}><Icon name="more" size={16} /></button>
  </li>
{/snippet}

{#snippet body(s: Section)}
  {#if s.rows.length}
    <ul id="chat-rows-{s.key}">{#each s.rows as c (c.id)}{@render row(c)}{/each}</ul>
  {:else if !s.headed}
    <p class="muted">No chats in the list: every one is archived.</p>
  {/if}
  {#if open(s)}
    {#if s.group && !s.chats.length && !s.archived}<p class="muted none">No chats</p>{/if}
    <!-- One button that turns into the other, as Archived does, so the focus stays on it. -->
    {#if s.rest || s.less}
      <button class="more" type="button" aria-expanded={s.less} aria-controls="chat-rows-{s.key}"
              onclick={() => remember(s.key, s.less ? 'open' : 'all')}>{s.less ? 'Less' : `More (${s.rest})`}</button>
    {/if}
    {#if s.archived}
      <button class="more" type="button" aria-expanded={!!showing[s.key]} aria-controls="chat-archived-{s.key}" onclick={() => toggleArchived(s.key)}>
        {showing[s.key] ? 'Hide archived' : `Archived (${s.archived})`}
      </button>
      <ul id="chat-archived-{s.key}" class="archived" aria-label={s.group ? `Archived chats in “${s.group.name}”` : 'Archived chats'} hidden={!showing[s.key]}>
        {#if showing[s.key]}{#if !rows[s.key]}<li class="muted">Loading…</li>{:else}{#each rows[s.key] ?? [] as c (c.id)}{@render row(c)}{/each}{/if}{/if}
      </ul>
    {/if}
  {/if}
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_element_interactions: its keys are its rows' (links, buttons, checkboxes), heard here once -->
<nav class="chats" class:selecting aria-label="Chats" bind:this={nav} tabindex="-1" onkeydown={keys}>
  {#if list === null}
    <p class="muted">Loading…</p>
  {:else if !list.length && !archived && !groups.length}
    <p class="muted">No chats yet. Start one with <a href="#/chat/new">New chat</a>: write @ and an agent’s name, then your message.</p>
  {:else}
    {#each secs as s (s.key)}
      {#if s.headed}
        {@const name = s.group?.name ?? 'Ungrouped'}
        <!-- Labelled by its name alone (its count is the header button's). -->
        <section class="sec" id="chat-section-{s.key}" aria-labelledby="chat-name-{s.key}">
          <div class="head">
            <h2>
              {#if s.group && naming?.id === s.group.id}
                <form class="rename" onsubmit={saveName}>
                  <input class="input group-box" bind:value={naming.name} maxlength="80" aria-label="Group name"
                         onkeydown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); stopNaming(s.group!.id); } }} />
                </form>
              {:else}
                <button class="toggle" type="button" aria-expanded={s.state !== 'closed'} aria-controls="chat-body-{s.key}"
                        onclick={() => remember(s.key, s.state === 'closed' ? 'open' : 'closed')}>
                  <span class="caret" class:down={s.state !== 'closed'}><Icon name="caret" size={14} /></span>
                  <span class="name" id="chat-name-{s.key}">{name}</span>
                  <span class="count">{s.chats.length}<span class="sr-only"> {s.chats.length === 1 ? 'chat' : 'chats'}</span></span>
                </button>
              {/if}
            </h2>
            {#if s.group}
              {@const id = `group:${s.group.id}`}
              <button class="dots" type="button" aria-label="Actions for group “{name}”" aria-haspopup="menu" aria-expanded={menu?.id === id}
                      onclick={(e) => (menu?.id === id ? closeMenu(false) : openMenu(id, e.currentTarget))}><Icon name="more" size={16} /></button>
            {/if}
          </div>
          <div id="chat-body-{s.key}">{@render body(s)}</div>
        </section>
      {:else}
        {@render body(s)}
      {/if}
    {/each}
  {/if}
  {#if selecting}
    {@const n = picked.length}
    {@const many = n > DELETE_MAX}
    <!-- Docked at the list's foot: it stays in view as the rows scroll under it. -->
    <div class="bar" role="toolbar" aria-label="{n} {n === 1 ? 'chat' : 'chats'} selected">
      <strong>{n} selected</strong>
      <button type="button" disabled={busy} onclick={() => archive(chosen, !allArchived)}>{allArchived ? 'Unarchive' : 'Archive'}</button>
      <button type="button" disabled={busy} onclick={() => (moving = chosen)}>Move to group…</button>
      <button type="button" class="danger" disabled={busy || many} aria-describedby={many ? 'chat-delete-max' : undefined}
              onclick={() => ask(picked)}>Delete</button>
      <button type="button" class="quiet" onclick={clear}>Clear</button>
      {#if many}<span class="why" id="chat-delete-max">Delete at most {DELETE_MAX} at once</span>{/if}
    </div>
  {/if}
</nav>

{#if menu && menuChat}
  {@const c = menuChat}
  <!-- svelte-ignore a11y_interactive_supports_focus: its items take the focus -->
  <div class="menu" role="menu" aria-label="Actions for “{c.title}”" bind:this={menuEl} style:left="{pos.left}px" style:top="{pos.top}px" onkeydown={menuKeys}>
    <button class="item" role="menuitem" type="button" onclick={() => act((x) => archive([x], x.archived_at === null))}>{c.archived_at ? 'Unarchive' : 'Archive'}</button>
    <button class="item" role="menuitem" type="button" onclick={() => asking(menuChat, (x) => (moving = [x]))}>Move to group…</button>
    <button class="item" role="menuitem" type="button" onclick={() => act(startRename)}>Rename</button>
    <button class="item danger" role="menuitem" type="button" onclick={() => asking(menuChat, (x) => ask([x.id]))}>Delete</button>
    <button class="item" role="menuitem" type="button" onclick={() => act((x) => select(x.id))}>Select</button>
  </div>
{:else if menu && menuGroup}
  {@const g = menuGroup}
  <!-- svelte-ignore a11y_interactive_supports_focus: its items take the focus -->
  <div class="menu" role="menu" aria-label="Actions for group “{g.name}”" bind:this={menuEl} style:left="{pos.left}px" style:top="{pos.top}px" onkeydown={menuKeys}>
    <button class="item" role="menuitem" type="button" onclick={() => actOnGroup((x) => (location.hash = `#/chat/new?group=${x.id}`))}>New chat in this group</button>
    <button class="item" role="menuitem" type="button" onclick={() => actOnGroup(startNaming)}>Rename</button>
    <button class="item danger" role="menuitem" type="button" onclick={() => asking(menuGroup, askGroup)}>Delete</button>
  </div>
{/if}

<ConfirmDialog open={confirming !== null} question={asked.question} detail={asked.detail} action={asked.action}
  onconfirm={() => confirming?.()} oncancel={() => (confirming = null)} />
<MoveDialog open={moving !== null} what={moving?.length === 1 ? `“${moving[0].title}”` : `${moving?.length ?? 0} chats`} {groups}
  current={moving?.length === 1 ? moving[0].group_id : undefined}
  onmove={(g) => moveTo(g)} oncreate={makeAndMove} oncancel={() => (moving = null)} />

<style>
  .chats { display: flex; flex-direction: column; gap: var(--s3); margin: 0 calc(-1 * var(--s2)); }
  .chats:focus { outline: none; }
  .chats > .muted { margin: 0; padding: 0 var(--s2); }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; align-items: center; gap: 2px; border-radius: var(--radius); }
  li:hover { background: var(--hover); }
  li.picked { background: var(--selected); }
  li a { flex: 1; min-width: 0; text-decoration: none; display: flex; flex-direction: column; gap: 2px; padding: var(--s2); border-radius: var(--radius); color: inherit; }
  li a.on { background: var(--selected); }
  li.muted { padding: var(--s2); }
  .title { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .archived .title { font-weight: 500; color: var(--ink-2); }
  .meta { font-size: var(--fs-sm); }
  .live { color: var(--accent); }
  .bad { color: var(--danger); }
  .more { align-self: flex-start; margin: 0 var(--s2); padding: 2px 0; border: 0; background: none; color: var(--ink-2); font-size: var(--fs-sm); cursor: pointer; }
  .more:hover { color: var(--ink); text-decoration: underline; }
  .rename { flex: 1; min-width: 0; padding: 4px var(--s1); }
  .rename .input { width: 100%; box-sizing: border-box; }

  /* The checkbox: out of view until something is selected, then on every row. The ⋯: always there. */
  .pick { display: none; flex: none; margin: 0 0 0 var(--s2); }
  .selecting .pick { display: block; }
  .dots { flex: none; display: grid; place-items: center; width: 32px; height: 32px; margin-right: 2px; padding: 0; border: 0; border-radius: 6px;
    background: none; color: var(--ink-2); }
  .dots:hover { background: var(--hover); color: var(--ink); }
  /* Where there's a hover (a mouse, a trackpad): the ⋯ until the row is pointed at or has the focus, and the checkbox,
     its room kept so the row doesn't shift, until the row is pointed at. On a touch screen they stay as above. */
  @media (hover: hover) and (pointer: fine) {
    .pick { display: block; visibility: hidden; }
    li:hover .pick, .selecting .pick { visibility: visible; }
    .dots { opacity: 0; }
    li:hover .dots, li:focus-within .dots, .dots[aria-expanded='true'] { opacity: 1; }
  }

  /* The selection bar: the board's SelectionBar look, docked at the foot of the list as it scrolls. */
  .bar {
    position: sticky; bottom: 0; z-index: 2; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1); margin: 0 var(--s1);
    padding: var(--s1) var(--s1) var(--s1) var(--s3); background: var(--ink); color: var(--bg); border-radius: 10px; box-shadow: var(--shadow);
    font-size: var(--fs-sm);
  }
  .bar strong { margin-right: auto; }
  .bar button { height: 30px; padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: inherit; }
  .bar button:hover { background: rgb(127 127 127 / 0.25); }
  .bar button:disabled { opacity: 0.45; cursor: not-allowed; background: none; }
  .bar .danger { color: color-mix(in srgb, var(--danger) 70%, var(--bg)); }
  .bar .quiet { opacity: 0.75; }
  .bar .why { flex-basis: 100%; padding-bottom: 2px; opacity: 0.8; }

  .menu { position: fixed; z-index: 55; width: 180px; padding: var(--s1); background: var(--raised); border: 1px solid var(--line); border-radius: 10px;
    box-shadow: var(--shadow); }
  .item { width: 100%; height: 32px; display: flex; align-items: center; padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: var(--ink);
    text-align: left; }
  .item:hover, .item:focus-visible { background: var(--hover); outline: none; }
  .item.danger { color: var(--danger); }
  /* A section: its header a button that collapses it, the group's ⋯ beside it. */
  .sec { display: flex; flex-direction: column; gap: var(--s1); }
  .head { display: flex; align-items: center; gap: 2px; }
  h2 { flex: 1; min-width: 0; margin: 0; font-size: var(--fs-sm); font-weight: 600; }
  .toggle { width: 100%; display: flex; align-items: center; gap: var(--s1); min-height: 32px; padding: 0 var(--s2); border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); text-align: left; }
  .toggle:hover { background: var(--hover); color: var(--ink); }
  .toggle .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .toggle .count { margin-left: auto; font-weight: 400; color: var(--ink-3, var(--ink-2)); }
  .caret { display: inline-grid; place-items: center; transition: transform 120ms ease; }
  .caret.down { transform: rotate(90deg); }
  @media (prefers-reduced-motion: reduce) { .caret { transition: none; } }
  .head .rename { padding: 2px var(--s1); }
  .none { margin: 0; padding: 0 var(--s2); font-size: var(--fs-sm); }
  .head .dots { opacity: 1; }
</style>
