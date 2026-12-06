<script lang="ts">
  // Contacts, a list-and-detail page (ListPane, docs/UI.md rules 6–10 and its Contacts section): the list at
  // #/contacts, A–Z under letter headings with an index down its side to jump by letter (tap or drag along it), or most
  // recently in touch first; a search (name, company, email, phone) and the planner's tags as filters; a row's initials,
  // name, company and role, and last contact. A contact's sheet in the detail at #/contacts/<id>, a new one at
  // #/contacts/new (the overlay's +). With nothing picked the list shows in full below 860 px, and the detail is empty
  // beside it. The list stays while a sheet shows (folded into its strip below 860 px), so its search, tags and sort are
  // there when you come back, and so is your place in it.
  // Contacts from notes: a moment an agent left to you, because its name could be more than one contact, waits in
  // your Inbox (ADR 0065), not here; its old address here, #/contacts/review/<id>, leads there (App's redirect).
  // "From notes" filters to the contacts with an entry an agent logged from what it read; a contact an agent made says
  // so in its row.
  // Merging (ADR 0065) shows in the detail too: #/contacts/<id>/merge picks the other contact, and
  // #/contacts/<id>/merge/<other> is the merge view (ContactMerge), the contact still marked in the list; from a
  // suggestion in your Inbox, #/contacts/<id>/merge/<other>/review/<decision>, so merging settles it.
  // staff-engineer: the list is the API's 500 most recently in touch; past 500 contacts, A–Z would leave out the least
  // recent from their letters, and the list needs paging or a sort on the server.
  import { onMount, tick, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { anchorOf, byLetter, createdBy, initials, jumpTarget, LETTERS, since, workLine, type Contact } from '../lib/contacts';
  import { tagStore } from '../lib/tagstore.svelte';
  import { tagKey } from '../lib/tags';
  import { toast } from '../lib/toasts.svelte';
  import ActionOverlay from './ActionOverlay.svelte';
  import ContactMerge from './ContactMerge.svelte';
  import ContactSheet from './ContactSheet.svelte';
  import ListPane from './ListPane.svelte';

  let hash = $state(location.hash);
  // What the detail shows: a contact's id, or `new`; null for nothing. `merging`: its merge view, and `other`, the
  // contact picked to merge it with (null while you pick).
  const ULID = '[0-9A-HJKMNP-TV-Z]{26}';
  const route = $derived(hash.match(new RegExp(`^#/contacts/(new|${ULID})$|^#/contacts/(${ULID})/merge(?:/(${ULID})(?:/review/(\\d+))?)?$`)));
  const open = $derived(route?.[1] ?? route?.[2] ?? null);
  const merging = $derived(!!route?.[2]);
  const other = $derived(route?.[3] ?? null);
  const review = $derived(route?.[4] ? Number(route[4]) : null);
  const contactId = $derived(open);
  // The sheet, one per contact; a new contact the sheet just made keeps its sheet (and the field you're typing in) as
  // the address becomes the contact's, and each New contact is a fresh one.
  let made: string | null = null; // the contact the open new sheet made
  let sheetKey = '';
  let fresh = 0;
  const sheet = $derived.by(() => {
    const c = contactId;
    if (c !== null && c === made) return sheetKey;
    made = null;
    return (sheetKey = c === 'new' ? `new-${++fresh}` : c ?? '');
  });
  let contacts = $state<Contact[] | null>(null);
  let q = $state('');
  let picked = $state<string[]>([]); // tag keys: any of them (as on goals)
  let fromNotes = $state(false); // only contacts with an entry from what an agent read
  const SORT = 'loam.contacts.sort';
  let sort = $state<'name' | 'recent'>(stored());
  let scroller = $state<HTMLElement>(); // ListPane's list scroller
  let narrow = $state(false); // ListPane: below 860 px, the list folds into its strip
  let pressed = $state<string | null>(null); // the letter under your finger while you drag along the index

  // The tags worth offering as filters: those on any contact, pinned ones first.
  const offered = $derived(tagStore.ordered([...new Map((contacts ?? []).flatMap((c) => c.tags).map((t) => [tagKey(t), t])).values()]));
  const shown = $derived.by(() => {
    const needle = q.trim().toLocaleLowerCase();
    return (contacts ?? []).filter((c) =>
      (!needle || [c.name, c.company, c.email, c.phone].some((v) => v?.toLocaleLowerCase().includes(needle)))
      && (!picked.length || c.tags.some((t) => picked.includes(tagKey(t))))
      && (!fromNotes || c.sourced_count > 0));
  });
  const sourced = $derived((contacts ?? []).some((c) => c.sourced_count > 0));

  const groups = $derived(sort === 'name' ? byLetter(shown) : []);
  const order = $derived(sort === 'name' ? groups.flatMap((g) => g.contacts) : shown); // as the list shows them

  function stored(): 'name' | 'recent' {
    try {
      return localStorage.getItem(SORT) === 'recent' ? 'recent' : 'name';
    } catch {
      return 'name'; // blocked storage: A–Z
    }
  }
  function sortBy(next: 'name' | 'recent') {
    sort = next;
    try {
      localStorage.setItem(SORT, next);
    } catch {
      // a private window: not remembered
    }
  }

  function jump(letter: string) {
    touch(); // the index is beside the rows, not in them: using it is moving in the list too
    const to = jumpTarget(letter, groups.map((g) => g.letter));
    // The group, not its heading: a sticky heading is drawn where it's stuck, not where its group starts.
    if (to) scroller?.querySelector<HTMLElement>(`[data-letter="${to}"]`)?.scrollIntoView({ block: 'start' });
  }
  // Tap a letter, or press and slide along the index: each letter you pass jumps there.
  function along(e: PointerEvent) {
    const letter = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-index]')?.dataset.index;
    if (letter && letter !== pressed) {
      pressed = letter;
      jump(letter);
    }
  }
  function press(e: PointerEvent) {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    e.preventDefault(); // no text selection, no focus ring for a drag
    pressed = null;
    along(e);
  }

  let loads = 0; // the latest load: one that lands after a newer one has started changes nothing
  /** The list, fresh; true if no newer load has started since. */
  async function load(): Promise<boolean> {
    const mine = ++loads;
    try {
      const got = await api.get<{ contacts: Contact[] }>('/contacts?limit=500');
      if (mine === loads) contacts = got.contacts;
    } catch (err) {
      if (mine === loads) toast(err instanceof HttpError ? err.message : 'Couldn’t load your contacts', { tone: 'error' });
    }
    return mine === loads;
  }

  let mounted = true; // the page is still here: a sheet's last save, landing after you left, has no list to reload
  onMount(() => {
    const onHash = () => (hash = location.hash);
    const onChanged = () => void load(); // a merge or an undo: contacts went or came back
    window.addEventListener('hashchange', onHash);
    window.addEventListener('loam:contacts', onChanged);
    void tagStore.load().catch(() => {});
    if (open !== null) void load(); // opened on a contact (Ctrl+K, a link, a reload): the list beside it too
    return () => {
      mounted = false;
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('loam:contacts', onChanged);
    };
  });

  /** A new contact the sheet made: the address becomes its own, in place of #/contacts/new (Back leads where you came
   *  from, never to an empty new contact), keeping the sheet. replace()'s hashchange comes later, as a task, so the hash
   *  follows here now. */
  function created(id: string) {
    made = id;
    if (location.hash !== '#/contacts/new') return;
    location.replace(`#/contacts/${id}`);
    hash = location.hash;
  }

  // Your place in the list as you open a contact from it: the list's order then, that contact, and how far down
  // the scroller its row was. By contact, not by scroll offset, so a contact deleted or renamed meanwhile lands you
  // near it.
  let place: { ids: string[]; id: string; top: number } | null = null;
  let was: string | null = null; // the contact open before this change of address
  const rowOf = (id: string) => scroller?.querySelector<HTMLElement>(`a.row[href="#/contacts/${id}"]`);
  const topOf = (el: HTMLElement) => el.getBoundingClientRect().top - scroller!.getBoundingClientRect().top;
  // You scrolled, tapped or typed in the list since you came back: the fresh list leaves it be. The list only notices
  // (its controls are inside it), so the a11y warning on its handlers is ignored below.
  let touched = false;
  const touch = () => (touched = true);
  // Before the list is hidden, while its rows still have a place on screen; sheet to sheet keeps the list's place. Only
  // a row you could see: one opened from Ctrl+K, out of view, isn't your place, and focus on it would be off screen.
  // Only below 860 px: wider, the list stays beside the sheet, where you left it, and keeps the focus where you put it.
  $effect.pre(() => {
    const now = open;
    untrack(() => {
      if (!now || was !== null) return;
      if (!narrow) return void (place = null);
      const el = rowOf(now);
      const r = el?.getBoundingClientRect();
      const s = scroller?.getBoundingClientRect();
      const seen = r && s && r.bottom > s.top && r.top < s.bottom;
      place = seen ? { ids: order.map((c) => c.id), id: now, top: topOf(el!) } : null;
    });
    was = now;
  });
  // The row back where it was, and focus on it. A jump, never a glide, so prefers-reduced-motion has nothing to stop.
  // Chromium keeps a hidden scroller's scrollTop, but this still gives focus back, lands near a contact deleted or
  // renamed meanwhile, and keeps your place where the browser has no overflow-anchor to hold it while the list changes.
  function restore() {
    const p = place;
    const id = p && !open ? anchorOf(p.ids, p.id, order.map((c) => c.id)) : null;
    const el = id ? rowOf(id) : null;
    if (!p || !el || !scroller) return;
    scroller.scrollTop += topOf(el) - p.top;
    el.focus({ preventScroll: true });
  }
  $effect(() => {
    if (open !== null) return;
    touched = false;
    untrack(restore); // at once, from the list as you left it
    // The list, fresh each time you come back to it from a contact, and your place again in that, unless you've moved
    // on in the meantime or a newer load is on its way.
    void load().then(async (latest) => {
      if (!latest) return;
      await tick();
      if (!touched) restore();
      if (!open) place = null;
    });
  });

  const toggle = (key: string) => (picked = picked.includes(key) ? picked.filter((k) => k !== key) : [...picked, key]);
  const closed = () => (location.hash = '#/contacts');
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  const said = $derived(contacts === null ? '' : plural(contacts.length, 'contact', 'contacts'));
</script>

{#snippet row(c: Contact)}
  <li>
    <a class="row" class:on={open === c.id} href="#/contacts/{c.id}" aria-current={open === c.id ? 'page' : undefined}>
      <span class="av" aria-hidden="true">{initials(c.name)}</span>
      <span class="who"><span class="name">{c.name}</span>{#if workLine(c)}<span class="work">{workLine(c)}</span>{/if}{#if createdBy(c)}<span
        class="work">{createdBy(c)}</span>{/if}</span>
      <span class="when" title={c.last_contact ?? ''}>{since(c.last_contact, board.today())}</span>
    </a>
  </li>
{/snippet}

<ListPane title="Contacts" current={open} count={contacts?.length} countLabel={said} bind:narrow bind:scroller>
  {#snippet meta()}{said}{/snippet}
  {#snippet column()}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="rows" onwheel={touch} ontouchmove={touch} onpointerdown={touch} onkeydown={touch}>
        <div class="tools">
          <input class="input" type="search" bind:value={q} placeholder="Find by name, company, email or phone" aria-label="Find a contact" />
          <span class="seg" role="radiogroup" aria-label="Sort">
            <button role="radio" aria-checked={sort === 'name'} class:on={sort === 'name'} onclick={() => sortBy('name')}>A–Z</button>
            <button role="radio" aria-checked={sort === 'recent'} class:on={sort === 'recent'} onclick={() => sortBy('recent')}>Recent</button>
          </span>
          {#if offered.length || sourced}
            <div class="chips" role="group" aria-label="Filters">
              {#if sourced}<button class="chip" aria-pressed={fromNotes} class:on={fromNotes} onclick={() => (fromNotes = !fromNotes)}>From notes</button>{/if}
              {#each offered as t (tagKey(t))}
                <button class="chip" data-badge={tagStore.badgeOf(t)} aria-pressed={picked.includes(tagKey(t))} class:on={picked.includes(tagKey(t))} onclick={() => toggle(tagKey(t))}>#{tagStore.display(tagKey(t))}</button>
              {/each}
            </div>
          {/if}
        </div>

        {#if contacts === null}
          <p class="muted">Loading…</p>
        {:else if !contacts.length}
          <p class="muted">No contacts yet. <a href="#/contacts/new">Add the first one</a>: a name is enough to start.</p>
        {:else if !shown.length}
          <p class="muted">No contact matches.</p>
        {:else if sort === 'name'}
          {#each groups as g (g.letter)}
            <section class="group" data-letter={g.letter}>
              <h2 class="label letter">{g.letter}</h2>
              <ul class="list">{#each g.contacts as c (c.id)}{@render row(c)}{/each}</ul>
            </section>
          {/each}
        {:else}
          <ul class="list">{#each shown as c (c.id)}{@render row(c)}{/each}</ul>
        {/if}
    </div>
  {/snippet}
  {#snippet side()}
    {#if groups.length}
      {@const present = new Set(groups.map((g) => g.letter))}
      <nav class="index" aria-label="Jump to a letter" onpointerdown={press} onpointermove={(e) => e.buttons && along(e)}
           onpointerup={() => (pressed = null)} onpointercancel={() => (pressed = null)}>
        {#each LETTERS as l (l)}
          <button data-index={l} class:has={present.has(l)} class:pressed={pressed === l} aria-label={l === '#' ? 'Other' : l}
                  tabindex={present.has(l) ? 0 : -1} onclick={() => jump(l)}>{l}</button>
        {/each}
      </nav>
    {/if}
  {/snippet}
  {#snippet detail()}
    <div class="scroll" tabindex="-1">
      {#if contactId && merging}
        {#key hash}<ContactMerge id={contactId} {other} {review} {contacts} />{/key}
      {:else if contactId}
        <!-- A sheet saving after you've left it changes nothing here: the list loads fresh on the way back anyway. -->
        {#key sheet}<ContactSheet id={contactId} onClose={closed} onChanged={() => { if (mounted) void load(); }} onCreated={created} />{/key}
      {/if}
    </div>
  {/snippet}
</ListPane>
<ActionOverlay label="Quick actions" create={{ label: 'New contact', onclick: () => (location.hash = '#/contacts/new') }} />

<style>
  /* The frame, the list's title and its fold are ListPane's; the index is its side, beside the rows' scroller. */
  .rows { display: flex; flex-direction: column; gap: var(--s3); }
  .scroll { min-height: 0; overflow: auto; }
  .scroll:focus { outline: none; }
  .tools { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .tools .input { flex: 1 1 100%; min-width: 0; }
  .seg { display: inline-grid; grid-template-columns: repeat(2, minmax(64px, 1fr)); gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg button { border: 0; background: none; height: 28px; border-radius: 6px; font-size: var(--fs-sm); color: var(--ink-2); }
  .seg button.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; flex-basis: 100%; }
  .chip { height: 24px; padding: 0 9px; border-radius: 12px; border: 1px solid var(--line-strong); background: none; color: var(--ink-2); font-size: var(--fs-xs); }
  .chip.on { background: color-mix(in srgb, var(--b, var(--accent)) 18%, transparent); border-color: color-mix(in srgb, var(--b, var(--accent)) 50%, transparent); color: var(--ink); }
  .group { display: flex; flex-direction: column; }
  .letter { position: sticky; top: 0; z-index: 1; margin: 0; padding: 10px 10px 4px; background: var(--bg); }
  .list { list-style: none; margin: 0; padding: 0; }
  /* A row: initials, name with company and role, last contact (docs/UI.md, Contacts). */
  .row { display: grid; grid-template-columns: 28px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 8px 10px;
         border-radius: var(--radius); color: inherit; text-decoration: none; }
  .row:hover { background: var(--hover); }
  .row.on { background: var(--selected); }
  .av { display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; background: var(--accent-soft); color: var(--accent);
        font-size: var(--fs-xs); font-weight: 600; }
  .who { display: flex; flex-direction: column; min-width: 0; }
  .name { font-weight: 600; overflow-wrap: anywhere; }
  .work { font-size: var(--fs-sm); color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .when { font-size: var(--fs-sm); color: var(--ink-3); white-space: nowrap; }
  /* The index: A–Z and # down the list's right edge, beside its scroller, the letters with contacts in the accent
     colour, the rest faint; it shrinks to fit. Below 860 px, where the list can take the whole width, it stops short of
     the overlay's + in the corner (ActionOverlay: a 34 px button, var(--s4) in). */
  .index { flex: none; width: 22px; box-sizing: border-box; padding-block: var(--s3); display: flex; flex-direction: column;
           justify-content: center; touch-action: none; user-select: none; -webkit-user-select: none; }
  @container listpane (width < 776px) { .index { padding-bottom: calc(34px + var(--s4) + var(--s2)); } }
  .index button { flex: 0 1 18px; min-height: 0; border: 0; background: none; padding: 0; font-size: 11px; font-weight: 600; line-height: 1;
                  color: var(--ink-3); opacity: 0.6; border-radius: 4px; }
  .index button.has { opacity: 1; color: var(--accent); }
  .index button.pressed { background: var(--accent); color: var(--accent-ink); opacity: 1; }
</style>
