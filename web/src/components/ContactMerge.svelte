<script lang="ts" module>
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';
  import { focusAfter, type UndoAnswer } from '../lib/contacts';
  import { decisions } from '../lib/decisions.svelte';

  /** The contacts changed outside a sheet (a merge, an undo): Contacts' list loads again, and so do the decisions in your
   *  Inbox (a merge settles those it touches; the duplicate check may add one). */
  export const changedContacts = () => {
    window.dispatchEvent(new Event('loam:contacts'));
    void decisions.load().catch(() => {});
  };

  /** Undo a merge (ADR 0065), from its toast or the kept contact's page: what it left as it was in words, and the
   *  contact that came back opens. Online only, as the merge: a plain request, never the outbox. */
  export async function undoMerge(mergeId: number): Promise<void> {
    try {
      const done = await api.post<UndoAnswer>(`/contact-merges/${mergeId}/undo`);
      changedContacts();
      focusAfter.heading = done.restored_id; // the contact that came back opens, its heading focused
      location.hash = `#/contacts/${done.restored_id}`;
      toast(done.message, { ms: 10_000 });
    } catch (err) {
      toast(err instanceof HttpError && err.status ? err.message : 'loam didn’t answer: the merge may not have been undone. Try again: undoing twice is safe.',
        { tone: 'error' });
    }
  }
</script>

<script lang="ts">
  // Merging two contacts (ADR 0065, docs/UI.md Contacts), in the detail of the Contacts page: at
  // #/contacts/<id>/merge you pick the other contact; at #/contacts/<id>/merge/<other> the two side by side, which one
  // stays, a choice per detail (the defaults loam gives), the joined context to edit, and what else the merge moves.
  // Merge is a plain request, online only, never queued in the outbox: a merge is of the two contacts as you saw them
  // (`seen`), so one changed since is refused (412) and shown, to look again. The kept contact opens, its toast offering
  // Undo, as its page does for 30 days. Everything here is shown as text: names, details and contexts may be an agent's.
  import { onMount, tick } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { dayLabel, loamDay } from '../lib/format';
  import {
    changesSince, contextSize, decisionsLine, DETAILS, FIELD, lookAgain, sideText, workLine, type Contact, type Detail, type MergePreview,
  } from '../lib/contacts';

  // `review`: the suggestion in your Inbox the view came from (Merge… there), which merging settles.
  let { id, other, review = null, contacts }: { id: string; other: string | null; review?: number | null; contacts: Contact[] | null } = $props();
  const uid = $props.id();
  let heading = $state<HTMLElement>();
  let notice = $state<HTMLElement>();
  let contextField = $state<HTMLTextAreaElement>();

  // --- picking the other -------------------------------------------------------------------------------------------
  let q = $state('');
  let asked = $state<Contact | null>(null); // the contact, from loam, when the list (its 500 most recent) hasn't it
  const me = $derived(contacts?.find((c) => c.id === id) ?? asked);
  // Not in the list: loam says who it is. A contact merged away since (Back after a merge) leads to the one it is now;
  // one gone, to its page, which says so. Never decided by the list alone: it holds 500, and reloads after an undo.
  $effect(() => {
    if (other || contacts === null || me) return;
    void api.get<Contact>(`/contacts/${id}`)
      .then((c) => { if (c.id !== id) location.replace(`#/contacts/${c.id}`); else asked = c; })
      .catch(() => location.replace(`#/contacts/${id}`));
  });
  // The other contact, found by loam: the list beside holds the 500 most recently in touch, and the likeliest
  // duplicates are often older. As you type, a moment after each key; the latest answer wins. `resultsFor`: the words
  // they answer. Enter acts on the first only once they answer what's typed; pressed sooner, it waits for that answer.
  let results = $state<Contact[] | null>(null);
  let resultsFor = $state<string | null>(null);
  let pendingEnter = $state(false);
  let asking = 0;
  $effect(() => {
    if (other) return;
    const needle = q.trim();
    const mine = ++asking;
    const timer = setTimeout(async () => {
      try {
        const got = await api.get<{ contacts: Contact[] }>(`/contacts?limit=51${needle ? `&q=${encodeURIComponent(needle)}` : ''}`);
        if (mine === asking) [results, resultsFor] = [got.contacts.filter((c) => c.id !== id).slice(0, 50), needle];
      } catch {
        if (mine === asking) [results, resultsFor] = [[], needle];
      }
    }, needle ? 150 : 0);
    return () => clearTimeout(timer);
  });
  const found = $derived(results ?? []);
  /** Enter in the search: the first match of what's typed, now or once loam answers it. */
  function enter() {
    if (resultsFor !== q.trim()) return void (pendingEnter = true);
    pendingEnter = false;
    if (found[0]) location.hash = `#/contacts/${id}/merge/${found[0].id}`;
  }
  $effect(() => {
    if (pendingEnter && resultsFor === q.trim()) enter();
  });

  // --- the view ----------------------------------------------------------------------------------------------------
  let view = $state<MergePreview | null>(null);
  let failed = $state(''); // the view couldn't open: why
  let keep = $state('');
  let fields = $state<Record<Detail, string>>({ name: '', email: '', phone: '', company: '', role: '' });
  let context = $state('');
  let busy = $state(false);
  let problem = $state(''); // the merge was refused or didn't land: why
  let changed = $state<string[]>([]); // a 412: what changed since
  let relooked = $state(''); // Look again: what it kept of your choices, and what it reset
  const size = $derived(contextSize(context));
  const kept = $derived(view?.contacts.find((c) => c.id === keep) ?? null);
  const gone = $derived(view?.contacts.find((c) => c.id !== keep) ?? null);
  const named = $derived(view?.contacts.find((c) => c.id === fields.name)?.name ?? kept?.name ?? ''); // the kept contact's name, as chosen
  const label = (d: Detail) => FIELD[d][0].toLocaleUpperCase() + FIELD[d].slice(1);

  /** The view, from loam's preview. `again` (Look again after a 412): your choices kept where they still mean the same
   *  (lib/contacts lookAgain), and which one stays as you had it. */
  async function open(again = false) {
    failed = '';
    problem = '';
    const was = again && view ? { view, chose: { fields: { ...fields }, context }, keep } : null;
    try {
      const v = await api.get<MergePreview>(`/contacts/${id}/merge?other=${encodeURIComponent(other!)}`);
      view = v;
      if (was) {
        const kept_ = lookAgain(was.view, was.chose, v);
        [keep, fields, context, relooked] = [was.keep, kept_.fields, kept_.context, kept_.said];
      } else {
        [keep, fields, context] = [v.keep, { ...v.fields }, v.context_md];
      }
    } catch (err) {
      failed = err instanceof HttpError && err.status ? err.message : 'loam didn’t answer: the merge view needs a connection.';
    }
    await tick();
    heading?.focus();
  }

  /** Merged: the kept contact opens in place of this view (Back skips it), with Undo in its toast. `mergeId` null: a
   *  merge whose answer was lost, found done on sending it again (no id to undo by here: the contact's page has it). */
  function finish(mergeId: number | null, contact: Contact, from: string, into: string) {
    focusAfter.heading = contact.id;
    changedContacts();
    location.replace(`#/contacts/${contact.id}`);
    toast(`Merged ${from} into ${into}`, { ms: 10_000, ...(mergeId === null ? {} : { action: { label: 'Undo', run: () => void undoMerge(mergeId) } }) });
  }

  async function merge(e: SubmitEvent) {
    e.preventDefault();
    if (!view || !kept || !gone || busy) return;
    if (size.over) return void contextField?.focus(); // Merge says why (its description): the context to shorten
    changed = [];
    relooked = '';
    // The browser knows it's offline: nothing is sent. Not loam's own flag (lib/connection): one lost answer sets that,
    // and sending again is how a lost merge is found done.
    if (!navigator.onLine) {
      problem = 'You’re offline: a merge needs loam to answer, so it’s never kept to send later. Merge again once you’re back online.';
      return void tick().then(() => notice?.focus());
    }
    busy = true;
    problem = '';
    const [from, into] = [gone.name, named]; // the merged contact as you saw it, the kept one as you named it
    try {
      const done = await api.post<{ merge_id: number; contact: Contact }>(`/contacts/${keep}/merge`, {
        other_id: gone.id, keep, fields, context_md: context, seen: Object.fromEntries(view.contacts.map((c) => [c.id, c.modified_at])),
        ...(review === null ? {} : { review_id: review }),
      });
      return finish(done.merge_id, done.contact, from, into);
    } catch (err) {
      if (err instanceof HttpError && err.status === 412) {
        changed = changesSince(view.contacts, (err.body?.contacts as Contact[] | undefined) ?? []);
        problem = 'Nothing was merged: a contact changed since you opened this. Look again before you merge.';
      } else if (err instanceof HttpError && err.code === 'merged') {
        // Sent again after an answer that was lost: merged already, into the one you chose, is done.
        const now = await api.get<Contact>(`/contacts/${gone.id}`).catch(() => null);
        const asChosen = now?.id === keep && DETAILS.every((d) => now[d] === view!.contacts.find((c) => c.id === fields[d])![d]);
        if (now && asChosen) return finish(null, now, from, into);
        problem = now ? `They were merged already, not as you chose here: check ${now.name}.` : err.message;
      } else if (err instanceof HttpError && err.status) {
        problem = err.message;
      } else {
        problem = 'loam didn’t answer, so it may have merged them or not. Merge again: if it did, it says so.';
      }
    } finally {
      busy = false;
    }
    await tick();
    notice?.focus();
  }

  onMount(() => {
    if (other) void open();
    else void tick().then(() => heading?.focus());
  });
</script>

<div class="page">
  {#if !other}
    <h1 tabindex="-1" bind:this={heading}>Merge {me?.name ?? 'this contact'} with…</h1>
    <p class="muted">Pick the other contact: the same person under another name or email. Next you choose what the one you
      keep has; nothing is merged until you say so.</p>
    <!-- Enter takes the first match: picking by keyboard needs no list navigation of its own. -->
    <input class="input" type="search" bind:value={q} aria-label="Find the other contact" aria-describedby="{uid}-count"
      placeholder="Name, company, email or phone"
      onkeydown={(e) => { if (e.key === 'Enter') { e.preventDefault(); enter(); } }} />
    <p class="muted count" id="{uid}-count" aria-live="polite">{results === null ? 'Loading…' : found.length
      ? `${found.length === 1 ? '1 contact' : `${found.length} contacts`}; Enter opens the first, ${found[0].name}` : 'No other contact matches.'}</p>
    <ul class="picks">
      {#each found as c (c.id)}
        <li><a href="#/contacts/{id}/merge/{c.id}"><span class="name">{c.name}</span>{#if workLine(c) || c.email}<span class="muted">{[c.email, workLine(c)].filter(Boolean).join(' · ')}</span>{/if}</a></li>
      {/each}
    </ul>
    <p><a class="btn quiet" href="#/contacts/{id}">Cancel</a></p>
  {:else if failed}
    <h1 tabindex="-1" bind:this={heading}>Merge two contacts</h1>
    <p class="notice danger" role="alert">{failed}</p>
    <p><a class="btn quiet" href="#/contacts/{id}">Back to the contact</a></p>
  {:else if !view || !kept || !gone}
    <p class="muted">Loading…</p>
  {:else}
    <h1 tabindex="-1" bind:this={heading}>Merge {view.contacts[0].name} and {view.contacts[1].name}</h1>
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions: Enter on a radio would submit the form, and merge; only the Merge button does -->
    <form onsubmit={merge} onkeydown={(e) => { if (e.key === 'Enter' && (e.target as HTMLElement).matches('input[type=radio]')) e.preventDefault(); }}>
      <fieldset class="keep">
        <legend class="label">Which one stays</legend>
        <div class="sides">
          {#each view.contacts as c (c.id)}
            <label class="side" class:on={keep === c.id}>
              <input type="radio" name="{uid}-keep" value={c.id} bind:group={keep} />
              <span class="who"><span class="name">{c.name}</span>
                {#if workLine(c)}<span class="muted">{workLine(c)}</span>{/if}
                <span class="muted">{c.entry_count === 1 ? '1 history entry' : `${c.entry_count} history entries`}{#if c.tags.length} · {c.tags.map((t) => `#${t}`).join(' ')}{/if}</span>
                <span class="muted">Made {dayLabel(loamDay(c.created_at), board.today())}</span></span>
            </label>
          {/each}
        </div>
        <p class="muted hint">{gone.name}’s id will lead to {named}: links, chats and agents’ memories that name it still find them.</p>
      </fieldset>

      {#each DETAILS as d (d)}
        <fieldset class="detail">
          <legend class="label">{label(d)}</legend>
          <div class="sides">
            {#each view.contacts as c (c.id)}
              <label class="side" class:on={fields[d] === c.id}>
                <input type="radio" name="{uid}-{d}" value={c.id} bind:group={fields[d]} />
                <span class="value" class:muted={!c[d]}>{sideText(c[d])}</span>
              </label>
            {/each}
          </div>
        </fieldset>
      {/each}

      <div class="field">
        <label class="label" for="{uid}-context">Context</label>
        <textarea class="context" id="{uid}-context" bind:this={contextField} bind:value={context} aria-describedby="{uid}-size" aria-invalid={size.over}></textarea>
        <p class="muted size" class:over={size.over} id="{uid}-size">{size.said}</p>
        <!-- Said once as the limit is crossed, and once as it's back under: the count above changes with every key. -->
        <p class="sr-only" role="status">{size.over ? 'The context is over a contact’s limit: Merge waits until it’s shorter.' : ''}</p>
      </div>

      <section class="moves" aria-labelledby="{uid}-moves">
        <h2 class="label" id="{uid}-moves">What else the merge does</h2>
        <ul>
          <li>{gone.entry_count === 1 ? '1 history entry' : `${gone.entry_count} history entries`} of {gone.name} {gone.entry_count === 1 ? 'moves' : 'move'} to {named}, as {gone.entry_count === 1 ? 'it is' : 'they are'}.</li>
          <li>{named} has both contacts’ tags{#if [...new Set([...kept.tags, ...gone.tags])].length}: {[...new Set([...kept.tags, ...gone.tags])].map((t) => `#${t}`).join(' ')}{/if}.</li>
          {#if view.decisions.length}
            <li>{decisionsLine(view.decisions)} in your Inbox name them: a change of {gone.name}, or a merge suggested of them with someone
              else, closes as out of date; a match names {named} instead.</li>
          {/if}
          <li>You can undo it for 30 days, from {named}’s page.</li>
        </ul>
      </section>

      {#if relooked}<p class="notice" role="status">{relooked}</p>{/if}
      {#if problem}
        <div class="notice danger" role="alert" tabindex="-1" bind:this={notice}>
          <p>{problem}</p>
          {#if changed.length}<ul>{#each changed as line, i (i)}<li>{line}</li>{/each}</ul>{/if}
        </div>
      {/if}
      <div class="buttons">
        {#if changed.length}
          <button class="btn primary" type="button" onclick={() => { changed = []; void open(true); }}>Look again</button>
        {:else}
          <!-- aria-disabled, not disabled, while the context is too long: still reachable, saying why. -->
          <button class="btn primary" disabled={busy} aria-disabled={size.over} aria-describedby={size.over ? `${uid}-size` : undefined}>{busy ? 'Merging…' : 'Merge'}</button>
        {/if}
        <a class="btn quiet" href="#/contacts/{id}">Cancel</a>
      </div>
    </form>
  {/if}
</div>

<style>
  .page { width: 100%; box-sizing: border-box; max-width: 760px; margin: 0 auto; padding: 32px var(--s5) var(--s7); display: flex; flex-direction: column; gap: var(--s4); }
  h1 { font-size: var(--fs-2xl); font-weight: var(--title-weight); margin: 0; letter-spacing: -0.02em; line-height: 1.15; overflow-wrap: anywhere; }
  h1:focus { outline: none; }
  p { margin: 0; }
  form { display: flex; flex-direction: column; gap: var(--s4); }
  fieldset { margin: 0; padding: 0; border: 0; min-width: 0; }
  legend { padding: 0; margin-bottom: var(--s2); }
  .sides { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s2); }
  .side { display: flex; align-items: flex-start; gap: var(--s2); padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius); cursor: pointer; min-width: 0; }
  .side.on { border-color: var(--accent); background: var(--accent-soft); }
  .side input { margin-top: 3px; flex: none; }
  .who { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .name { font-weight: 600; overflow-wrap: anywhere; }
  .value { overflow-wrap: anywhere; white-space: pre-wrap; }
  .who .muted, .hint, .size, .count { font-size: var(--fs-sm); }
  .hint { margin-top: var(--s2); }
  .field { display: flex; flex-direction: column; gap: var(--s2); }
  .context { box-sizing: border-box; width: 100%; min-height: 160px; resize: vertical; border: 1px solid var(--line-strong); border-radius: var(--radius); padding: 10px;
             background: var(--bg); color: var(--ink); outline: none; font: var(--fs-md) / 1.5 var(--mono); }
  .context:focus { border-color: var(--accent); }
  .size.over { color: var(--danger); }
  .btn[aria-disabled='true'] { opacity: 0.5; cursor: default; }
  .moves ul, .notice ul { margin: var(--s2) 0 0; padding-left: 1.2em; }
  .moves li { margin: 2px 0; overflow-wrap: anywhere; }
  .notice:focus { outline: 2px solid var(--danger); outline-offset: 2px; }
  .buttons { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .picks { list-style: none; margin: 0; padding: 0; }
  .picks a { display: flex; flex-direction: column; padding: 8px 10px; border-radius: var(--radius); color: inherit; text-decoration: none; }
  .picks a:hover, .picks a:focus-visible { background: var(--hover); }
  .picks .muted { font-size: var(--fs-sm); overflow-wrap: anywhere; }
  /* A phone: the two sides one above the other, each still a whole row to tap. */
  @media (max-width: 600px) {
    .page { padding: var(--s5) var(--s4) var(--s7); }
    .sides { grid-template-columns: minmax(0, 1fr); }
  }
</style>
