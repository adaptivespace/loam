<script lang="ts">
  // Your Inbox (ADR 0030): everything that waits for you, in one list, in four kinds (lib/inbox), each row
  // marked with its kind. Approve: a message or a GitHub write the gateway held (InboxApproval: Send or Allow once,
  // Allow always… with what it changes and the code, Discard or Refuse), and a hook's call for its agent
  // (InboxHookCall: a goes to Allow once, d and n open Allow for 30 days… and Allow from now on… with the code, x
  // dismisses). Needs you: the contact decisions an agent left
  // you (ADR 0065: a moment added to a contact, made a contact of its own, or ignored; a held change applied or
  // dismissed; a suggested merge opened or said not to be one), a source a curator couldn't place and a vault lint's
  // problem (filed by you, or dismissed), a job's sources waiting on a level (where to change
  // it), USER.md's suggestions (on User & Memory). Problems: a source that needs a look (its page, or dismissed),
  // a write refused for a level (what the agent tried and why, its rights, or dismissed, everywhere). To
  // plan: work a source brought, placed on a day, week or month, which creates the goal, or dismissed. Approvals first,
  // then the questions, the problems and the planning, newest first within each; filterable by kind while more than one
  // waits. The keys go through the board's layers (lib/keys): j/k move; on work t w m d place and x dismisses; on a
  // moment a adds (a chooser when it could be several), n makes a new contact, x ignores; on a change a applies (not
  // once it's changed since), x dismisses; on a suggested merge o opens the merge view, x says they aren't the same;
  // Shift X, with a note; on a held one a goes to Send or Allow once, which Enter or a click then does (no key alone
  // sends anything), and x discards or refuses it, asking first while it may be being sent; on the rest o opens where
  // it's settled and x dismisses. A dialog above (the date picker, the chooser, search) holds them, and typing never
  // fires one. The keys move the focus to the selected row's first choice, whose group names the row, so a screen
  // reader reads what they act on (on a held one the row itself, named by what it asks: never Send, so a stray Enter
  // sends nothing); focusing any of a row's controls selects it. Everything an agent wrote is shown as
  // text, never as markup.
  import { onMount, tick, untrack } from 'svelte';
  import { board } from '../lib/board.svelte';
  import {
    candidateLine, changeTitle, createdBy, FIELD, givenLine, mergeAddress, mergeTitle, mergeWhy, nowText, question, sourceLabel, valueText, type ChangeReview,
    type Contact, type MatchReview, type MergeReview, type Review,
  } from '../lib/contacts';
  import { decisions, kept, step } from '../lib/decisions.svelte';
  import { ago, dayLabel, periodLabel } from '../lib/format';
  import { gateway } from '../lib/gateway.svelte';
  import { counted, KINDS, rowsOf, sourceTrouble, waitingLine, type Kind, type Row } from '../lib/inbox';
  import { lists, loadOthers } from '../lib/inbox.svelte';
  import { entryFrom, integrations } from '../lib/integrations.svelte';
  import { bind } from '../lib/keys';
  import { noteHref, ruleLabel } from '../lib/knowledge';
  import { heldLink, needs, type Held, type Review as Question } from '../lib/needs.svelte';
  import { outcome, refusals, tried } from '../lib/refusals.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { PLACES, unplanned, type Entry } from '../lib/unplanned.svelte';
  import InboxApproval from './InboxApproval.svelte';
  import InboxHookCall from './InboxHookCall.svelte';
  import PeriodPicker from './PeriodPicker.svelte';
  import TitleRow from './TitleRow.svelte';

  let failed = $state('');
  let picking = $state<number | null>(null); // the entry whose date is being picked
  let choosing = $state<number | null>(null); // the decision whose candidates are being chosen from
  let noting = $state<number | null>(null); // the decision being ignored with a note
  let note = $state('');
  let expanded = $state<number[]>([]); // decisions whose whole text shows
  let list = $state<HTMLUListElement>();
  let chosen = $state<Kind>('all');
  const approvals: Record<number, InboxApproval | undefined> = $state({}); // each held one's row, for the keys
  const calls: Record<number, InboxHookCall | undefined> = $state({}); // and each hook call's

  const all = $derived(lists());
  const n = $derived(counted(all));
  const several = $derived(KINDS.filter((k) => k.kind !== 'all' && n[k.kind] > 0).length > 1);
  // One kind left, nothing to filter; the kind chosen, settled: all of it.
  const kind = $derived(several && (chosen === 'all' || n[chosen] > 0) ? chosen : 'all');
  const rows = $derived(rowsOf(all, kind));
  const keys = $derived(rows.map((r) => r.key));
  const loaded = $derived(unplanned.loaded && decisions.loaded);
  let fresh = $state(false); // this page's own load is in: the lists loaded when loam started may lack a newer decision
  let wanted = $state<string | null>(null); // a decision the address named (#/inbox/review/<id>), selected once fresh
  let selected = $state<string | null>(null);
  let before: string[] = [];
  $effect(() => {
    const now = keys, want = wanted, ready = fresh;
    if (!loaded) return;
    if (want !== null) {
      if (!ready) return;
      wanted = null;
      selected = kept([], want, now); // settled since: the first row, never a selection on nothing
      void focusSelected();
    } else untrack(() => (selected = kept(before, selected, now)));
    before = now;
  });
  const current = $derived(rows.find((r) => r.key === selected) ?? null);
  const EMPTY: Record<Kind, string> = { all: 'Nothing waits for you.', approve: 'Nothing to approve.', needs: 'Nothing needs you.', problem: 'No problems.', plan: 'Nothing to plan.' };
  const TAG: Record<Row['kind'], string> = { approve: 'Approve', needs: 'Needs you', problem: 'Problem', plan: 'To plan' };

  /** The focus to the selected row's first choice; on a held one (InboxApproval) to the row itself, so a stray Enter
   *  sends nothing: a goes on to Send or Allow once. */
  async function focusSelected() {
    await tick();
    const row = list?.querySelector(`[data-key="${selected}"]`);
    (row?.querySelector<HTMLElement>('[data-row-focus]') ?? row?.querySelector<HTMLElement>('.choices :is(button, a)'))?.focus();
  }

  function choose(entry: Entry, p: (typeof PLACES)[number]) {
    if (p.pick) return void (picking = entry.id);
    void unplanned.place(entry.id, p.horizon, null, p.label);
    void focusSelected();
  }

  function pickDate(id: number, date: string) {
    picking = null;
    void unplanned.place(id, 'day', date, periodLabel('day', date));
    void focusSelected();
  }

  /** A key's place for the selected entry; false (no entry selected) lets it fall through. */
  function byKey(key: string) {
    const p = PLACES.find((c) => c.key === key);
    if (current?.type !== 'plan' || !p) return false;
    choose(current.entry, p);
  }

  function dismiss(id: number) {
    void unplanned.dismiss(id);
    void focusSelected();
  }

  function add(r: MatchReview, c: Contact) {
    choosing = null;
    void decisions.settle(r.id, { action: 'add', contact_id: c.id }, `Added to ${c.name}`);
    void focusSelected();
  }

  /** Add to…: the one candidate, or a chooser of them; again, the chooser closes. */
  function addTo(r: MatchReview) {
    if (r.candidates.length === 1) return add(r, r.candidates[0]);
    if (r.candidates.length) choosing = choosing === r.id ? null : r.id;
  }

  // The chooser and the note form close with their row: settled, here or in another tab, or filtered out.
  $effect(() => {
    if (choosing !== null && !keys.includes(`c${choosing}`)) choosing = null;
    if (noting !== null && !keys.includes(`c${noting}`)) noting = null;
  });

  function create(r: MatchReview) {
    void decisions.settle(r.id, { action: 'create' }, `Made a contact of ${r.name}`);
    void focusSelected();
  }

  /** Ignore a moment, dismiss a change, or say a suggested pair isn't one person (never suggested again): nothing
   *  written, with your note if you wrote one. */
  function pass(r: Review, withNote = '') {
    noting = null;
    const said = withNote.trim();
    if (r.kind === 'match') void decisions.settle(r.id, said ? { action: 'ignore', note: said } : { action: 'ignore' }, 'Ignored');
    else void decisions.settle(r.id, said ? { action: 'dismiss', note: said } : { action: 'dismiss' },
      r.kind === 'merge' ? 'Not the same: never suggested again' : 'Dismissed');
    void focusSelected();
  }

  /** Apply a held change, while it still holds what it held: loam checks again, and answers 409 stale otherwise. */
  function apply(r: ChangeReview) {
    if (r.stale) return false;
    void decisions.settle(r.id, { action: 'apply' }, 'Applied');
    void focusSelected();
  }

  /** Merge…: the merge view of the pair, with this decision, so merging settles it. */
  function openMerge(r: MergeReview) {
    location.hash = mergeAddress(r);
  }

  /** A curator's question: you filed it yourself, or dismiss it. */
  async function resolve(q: Question, outcome: 'filed' | 'dismissed') {
    try {
      await needs.resolve(q, outcome);
      toast(outcome === 'filed' ? 'Marked as filed' : 'Dismissed');
    } catch {
      toast('Couldn’t do that; try again', { tone: 'error' });
    }
    void focusSelected();
  }

  /** A source that needs a look, seen: it leaves until it needs one again. */
  async function acknowledge(id: number) {
    try {
      await integrations.acknowledge(id);
      await integrations.load();
      toast('Dismissed');
    } catch {
      toast('Couldn’t do that; try again', { tone: 'error' });
    }
    void focusSelected();
  }

  /** A write refused for a level, seen: gone from your Inbox everywhere. */
  async function forget(key: string) {
    try {
      await refusals.dismiss(key);
      toast('Dismissed');
    } catch {
      toast('Couldn’t do that; try again', { tone: 'error' });
    }
    void focusSelected();
  }

  let noteField = $state<HTMLInputElement>();
  function startNote(r: Review) {
    note = '';
    noting = r.id;
    void tick().then(() => noteField?.focus()); // `autofocus` acts only as a page loads, never on a field added later
  }

  /** A contact key for the selected decision; false (no decision selected) lets it fall through. */
  function onDecision(act: (r: Review) => unknown) {
    if (current?.type !== 'contact') return false;
    return act(current.review);
  }

  /** Where the selected row is settled, when that's elsewhere (o): its one link. */
  const elsewhere = (r: Row | null): { href: string; text: string } | null => {
    if (r?.type === 'question') return { href: questionHref(r.question), text: 'Open' };
    if (r?.type === 'hold') return holdLink(r.hold);
    if (r?.type === 'suggestions') return { href: '#/settings/memory', text: 'Review them' };
    if (r?.type === 'source') return { href: `#/settings/sources/${r.source.id}`, text: `Open ${r.source.name}` };
    if (r?.type === 'refusal') return { href: `#/settings/agents/${r.refusal.agent_id}/access`, text: `Change what ${r.refusal.agent} can do…` };
    return null;
  };
  const questionHref = (q: Question) => (q.document_id ? `#/reader/${q.document_id}` : noteHref(q.vault_id, q.path));
  const holdLink = (h: Held) => heldLink(h) ?? { href: `#/settings/sources/${h.vault_id}`, text: `${h.name}’s settings` };

  /** x on the selected row: dismiss, ignore, discard or refuse it; false where there's nothing to dismiss. */
  function drop() {
    const r = current;
    if (!r) return false;
    if (r.type === 'plan') dismiss(r.entry.id);
    else if (r.type === 'contact') pass(r.review);
    else if (r.type === 'draft') approvals[r.draft.id]?.drop();
    else if (r.type === 'call') calls[r.call.id]?.drop();
    else if (r.type === 'question') void resolve(r.question, 'dismissed');
    else if (r.type === 'source') void acknowledge(r.source.id);
    else if (r.type === 'refusal') void forget(r.refusal.key);
    else return false;
  }

  function move(by: -1 | 1) {
    selected = step(keys, selected, by);
    void focusSelected();
  }

  // The chooser holds the keys while it's open: j/k between its candidates, Enter (the focused button's own) adds,
  // Esc closes it. Its first candidate has the focus.
  let chooser = $state<HTMLElement>();
  $effect(() => {
    if (choosing === null) return;
    void tick().then(() => chooser?.querySelector('button')?.focus());
    const by = (n: number) => {
      const buttons = [...(chooser?.querySelectorAll<HTMLButtonElement>('button[data-candidate]') ?? [])];
      const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
      buttons[Math.min(Math.max(at + n, 0), buttons.length - 1)]?.focus();
    };
    return bind({ selNext: () => by(1), selPrev: () => by(-1), escape: () => { choosing = null; void focusSelected(); } }, { exclusive: true });
  });

  // #/inbox/review/<id> (a moment's old address on the Contacts page leads here, on arriving or with the Inbox open):
  // that decision is wanted, selected once this page's load is in (above), and the address is the Inbox's own again.
  let hash = $state(location.hash);
  $effect(() => {
    const review = hash.match(/^#\/inbox\/review\/(\d+)$/)?.[1];
    if (!review) return;
    wanted = `c${review}`;
    location.replace('#/inbox');
    hash = location.hash;
  });

  onMount(() => {
    const onHash = () => (hash = location.hash);
    window.addEventListener('hashchange', onHash);
    // A write refused puts its row back: selected again.
    unplanned.restored = (id) => (selected = `u${id}`);
    decisions.restored = (id) => (selected = `c${id}`);
    Promise.all([unplanned.load(), decisions.load(), loadOthers()]).then(() => (fresh = true), (e) => (failed = e instanceof Error ? e.message : 'loam didn’t answer'));
    const unbind = bind({
      selPrev: () => move(-1),
      selNext: () => move(1),
      today: () => byKey('t'),
      movePicker: () => byKey('m'),
      place: (e) => (current?.type === 'call' ? (e.key === 'd' ? calls[current.call.id]?.days() ?? false : false) : byKey(e.key)),
      done: (e) => (e.key === 'x' ? drop() : false),
      decide: () => {
        if (current?.type === 'draft') return approvals[current.draft.id]?.toPrimary() ?? false;
        if (current?.type === 'call') return calls[current.call.id]?.toPrimary() ?? false;
        return onDecision((r) => (r.kind === 'change' ? apply(r) : r.kind === 'match' ? addTo(r) : false));
      },
      open: () => {
        if (current?.type === 'contact') return current.review.kind === 'merge' ? openMerge(current.review) : false;
        const to = elsewhere(current);
        if (!to) return false;
        location.hash = to.href;
      },
      new: () => (current?.type === 'call' ? calls[current.call.id]?.always() ?? false
        : current?.type === 'contact' && current.review.kind === 'match' ? create(current.review) : false),
      decideNote: () => onDecision(startNote),
      filterAll: () => (several ? void (chosen = 'all') : false),
      filterChip: (e) => {
        const k = KINDS[Number(e.key)];
        return several && k && n[k.kind] ? void (chosen = k.kind) : false;
      },
    });
    return () => {
      unbind();
      window.removeEventListener('hashchange', onHash);
      unplanned.restored = decisions.restored = null;
    };
  });
</script>

<!-- Ignoring a moment or dismissing a change, with your note. -->
{#snippet noteForm(r: Review)}
  {#if noting === r.id}
    <form class="note" onsubmit={(e) => { e.preventDefault(); pass(r, note); }}>
      <!-- With a note, the decision teaches memory (ADR 0065 §5): your shared view, read by the agents that read your profile. -->
      <label for="note-{r.id}">Your note</label>
      <input id="note-{r.id}" class="input" maxlength="300" bind:this={noteField} bind:value={note} aria-describedby="note-{r.id}-hint"
             onkeydown={(e) => { if (e.key === 'Escape') { noting = null; void focusSelected(); } }} />
      <span class="hint muted" id="note-{r.id}-hint">Goes to memory, for the agents that read your profile</span>
      <button class="btn" type="submit">{r.kind === 'match' ? 'Ignore' : r.kind === 'merge' ? 'Not the same' : 'Dismiss'}</button>
      <button class="btn quiet" type="button" onclick={() => { noting = null; void focusSelected(); }}>Cancel</button>
    </form>
  {/if}
{/snippet}

{#snippet kindTag(row: Row, label = TAG[row.kind])}<span class="kind {row.kind}">{label}</span>{/snippet}

<!-- A tap outside the chooser closes it, as outside the date picker; Add to… itself toggles it. -->
<svelte:window onpointerdown={(e) => { if (choosing !== null && !(e.target as Element).closest(`.chooser, [data-chooser="${choosing}"]`)) choosing = null; }} />

<!-- A full-width page (docs/UI.md, Inbox): the title row, then the rows on the raised surface. -->
<div class="page">
  <TitleRow title="Inbox">
    {#snippet meta()}{#if loaded && !failed}{`${waitingLine(n)} · `}{/if}agents never see your Inbox{/snippet}
    {#snippet right()}
      <!-- The key legend (rule 18's one exception): the keys act on the selected row, so it follows its kind; each
           button's tooltip says its key too. -->
      {#if current?.type === 'contact' && current.review.kind === 'merge'}
        <p class="keys" aria-hidden="true"><kbd>o</kbd> Merge… · <kbd>x</kbd> Not the same · <kbd>Shift X</kbd> with a note</p>
      {:else if current?.type === 'contact' && current.review.kind === 'change'}
        <p class="keys" aria-hidden="true">{#if !current.review.stale}<kbd>a</kbd> Apply ·{' '}{/if}<!-- a block drops its last space --><kbd>x</kbd> Dismiss · <kbd>Shift X</kbd> with a note</p>
      {:else if current?.type === 'contact'}
        <p class="keys" aria-hidden="true"><kbd>a</kbd> Add to… · <kbd>n</kbd> New contact · <kbd>x</kbd> Ignore · <kbd>Shift X</kbd> with a note</p>
      {:else if current?.type === 'call'}
        <p class="keys" aria-hidden="true">{#if !current.call.problem}<kbd>a</kbd> Go to Allow once · <kbd>d</kbd> Allow for 30 days… · <kbd>n</kbd> Allow from now on… ·{' '}{/if}<kbd>x</kbd> Dismiss</p>
      {:else if current?.type === 'draft'}
        <p class="keys" aria-hidden="true"><kbd>a</kbd> Go to {current.draft.github ? 'Allow once' : 'Send'} · <kbd>x</kbd> {current.draft.github ? 'Refuse' : 'Discard'}</p>
      {:else if current && current.type !== 'plan'}
        <p class="keys" aria-hidden="true"><kbd>o</kbd> {elsewhere(current)?.text}{#if current.type !== 'hold' && current.type !== 'suggestions'}{' · '}<kbd>x</kbd> Dismiss{/if}</p>
      {:else}
        <p class="keys" aria-hidden="true"><kbd>t</kbd> Today · <kbd>w</kbd> This week · <kbd>m</kbd> This month · <kbd>d</kbd> Pick a date · <kbd>x</kbd> Dismiss</p>
      {/if}
    {/snippet}
  </TitleRow>
  <div class="body">

  {#if several}
    <div class="filters" role="group" aria-label="Show">
      {#each KINDS as f, i (f.kind)}
        {#if f.kind === 'all' || n[f.kind]}
          <button class="chip" class:on={kind === f.kind} aria-pressed={kind === f.kind} title="{f.label} ({i})" onclick={() => (chosen = f.kind)}>{f.label} <span class="n">{n[f.kind]}</span></button>
        {/if}
      {/each}
    </div>
  {/if}

  {#if gateway.stopped && n.approve && (kind === 'all' || kind === 'approve')}
    <p class="notice danger stopped" role="status">Everything agents send is stopped: nothing here can be sent or allowed until you turn it back on in <a href="#/settings/approvals">Settings → Approval rules</a>. Discard and Refuse still work.</p>
  {/if}

  {#if failed}
    <p class="notice danger" role="alert">Couldn’t load your Inbox: {failed}</p>
  {:else if loaded && !rows.length}
    <p class="empty muted">{EMPTY[kind]}</p>
  {/if}

  <ul bind:this={list} aria-label="Inbox">
    {#each rows as row (row.key)}
      {@const on = row.key === selected}
      <li class="entry" class:selected={on} class:full={row.type === 'draft' || row.type === 'call'} data-key={row.key} aria-current={on ? 'true' : undefined} onfocusin={() => (selected = row.key)}>
        {#if row.type === 'draft'}
          <InboxApproval d={row.draft} bind:this={approvals[row.draft.id]} />
        {:else if row.type === 'call'}
          <InboxHookCall c={row.call} bind:this={calls[row.call.id]} />
        {:else if row.type === 'plan'}
          {@const entry = row.entry}
          {@const from = entryFrom(entry, integrations.list)}
          <div class="what">
            {@render kindTag(row)}
            <span class="source" title="From {from}">{from}</span>
            <span class="title">{entry.title}</span>
            {#each entry.tags as tag (tag)}<span class="tag">#{tag}</span>{/each}
            <time class="age" datetime={entry.created_at}>{ago(entry.created_at, board.now)}</time>
          </div>
          <div class="choices" role="group" aria-label="Place “{entry.title}”">
            {#each PLACES as p (p.label)}
              <button class="btn" class:suggested={!p.pick && entry.horizon === p.horizon} aria-keyshortcuts={p.key} title="{p.label} ({p.key})"
                      aria-haspopup={p.pick ? 'dialog' : undefined} aria-expanded={p.pick ? picking === entry.id : undefined}
                      onclick={() => choose(entry, p)}>
                {p.label}{#if !p.pick && entry.horizon === p.horizon}<span class="sr-only"> (suggested)</span>{/if}
              </button>
            {/each}
            <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x)" onclick={() => dismiss(entry.id)}>Dismiss</button>
          </div>
          {#if picking === entry.id}
            <PeriodPicker horizon="day" value={board.today()} onPick={(d) => pickDate(entry.id, d)}
                          onClose={() => { picking = null; void focusSelected(); }} />
          {/if}
        {:else if row.type === 'question'}
          {@const q = row.question}
          {@const name = q.title ?? (q.document_id ? 'an article no longer in your library' : q.path)}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Notes</span>
            <span class="title">{q.kind === 'lint' ? `${q.agent} found a problem in “${name}”` : `${q.agent} couldn’t file “${name}”: where should it go?`}</span>
            <time class="age" datetime={q.at}>{ago(q.at, board.now)}</time>
            <p class="said">{q.reason}</p>
            <p class="by">{q.kind === 'lint' ? `The vault lint · ${ruleLabel(q.rule ?? '')}` : `The ${q.job} job`} · file it yourself and say so, or dismiss it</p>
          </div>
          <div class="choices" role="group" aria-label="Settle “{name}”">
            <a class="btn" href={questionHref(q)} aria-keyshortcuts="o" title="Open (o)">Open</a>
            <button class="btn" title="You filed it yourself" onclick={() => resolve(q, 'filed')}>Filed</button>
            <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x)" onclick={() => resolve(q, 'dismissed')}>Dismiss</button>
          </div>
        {:else if row.type === 'hold'}
          {@const h = row.hold}
          {@const to = holdLink(h)}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Notes</span>
            <span class="title">{h.sources === null ? `${h.agent} can’t check ${h.name}` : `${h.sources} ${h.sources === 1 ? 'source waits' : 'sources wait'} to be filed in ${h.name}`}</span>
            <p class="said">{h.reason}</p>
            <p class="by">{h.agent} · {h.job}</p>
          </div>
          <div class="choices" role="group" aria-label="What waits on {h.name}">
            <a class="btn" href={to.href} aria-keyshortcuts="o" title="{to.text} (o)">{to.text}</a>
          </div>
        {:else if row.type === 'suggestions'}
          {@const count = row.suggestions.length}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Memory</span>
            <span class="title">{count} suggested {count === 1 ? 'change' : 'changes'} to what agents know about you</span>
            <time class="age" datetime={row.at}>{ago(row.at, board.now)}</time>
            <p class="by">From the nightly review: see each change on User & Memory, and approve or dismiss it there.</p>
          </div>
          <div class="choices" role="group" aria-label="Suggested changes to what agents know about you">
            <a class="btn" href="#/settings/memory" aria-keyshortcuts="o" title="Review them (o)">Review them</a>
          </div>
        {:else if row.type === 'source'}
          {@const s = row.source}
          {@const trouble = sourceTrouble(s)}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Source</span>
            <span class="title">{trouble.title}</span>
            {#if s.last_run_at}<time class="age" datetime={s.last_run_at}>{ago(s.last_run_at, board.now)}</time>{/if}
            <p class="said">{trouble.said}</p>
            {#if s.last_success_at}<p class="by">Agents see it as it was {ago(s.last_success_at, board.now)}, when it last synced.</p>{/if}
          </div>
          <div class="choices" role="group" aria-label="{s.name} needs a look">
            <a class="btn" href="#/settings/sources/{s.id}" aria-keyshortcuts="o" title="Open {s.name} (o)">Open {s.name}</a>
            <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x): until it needs you again" onclick={() => acknowledge(s.id)}>Dismiss</button>
          </div>
        {:else if row.type === 'refusal'}
          {@const r = row.refusal}
          <div class="what decision">
            {@render kindTag(row, 'Refused')}
            <span class="source">{r.kind === 'github' ? 'GitHub' : r.kind === 'note' ? 'Note' : 'Message'}</span>
            <span class="title">{tried(r)}</span>
            <time class="age" datetime={r.at}>{ago(r.at, board.now)}</time>
            <!-- loam's reason, as the agent was told it: text. -->
            <p class="said">{outcome(r)}</p>
            <p class="by">{r.repeats ? `It tried ${r.repeats + 1} times. ` : ''}If {r.agent} should be able to, change what it can read or where it may write; otherwise there’s nothing to do.</p>
          </div>
          <div class="choices" role="group" aria-label="Refused: {tried(r)}">
            <a class="btn" href="#/settings/agents/{r.agent_id}/access" aria-keyshortcuts="o" title="Change what {r.agent} can do (o)">Change what {r.agent} can do…</a>
            <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x)" onclick={() => forget(r.key)}>Dismiss</button>
          </div>
        {:else if row.review.kind === 'match'}
          {@const r = row.review}
          {@const given = givenLine(r)}
          {@const long = r.text.length > 240 || r.text.includes('\n')}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Contact</span>
            <span class="title">{question(r)}</span>
            {#if given}<span class="tag">{given}</span>{/if}
            <time class="age" datetime={r.created_at}>{ago(r.created_at, board.now)}</time>
            <p class="by">{r.author} · from {#if r.link}<a href={r.link}>{sourceLabel(r.source)}</a>{:else}{sourceLabel(r.source)}{/if} · <time
              datetime={r.day}>{dayLabel(r.day, board.today())}</time></p>
            <p class="said" class:clamped={long && !expanded.includes(r.id)}>{r.text}</p>
            {#if long}
              <button class="link" aria-expanded={expanded.includes(r.id)}
                      onclick={() => (expanded = expanded.includes(r.id) ? expanded.filter((i) => i !== r.id) : [...expanded, r.id])}>
                {expanded.includes(r.id) ? 'Less' : 'More'}</button>
            {/if}
            {#if r.candidates.length}
              <ul class="candidates" aria-label="Who “{r.name}” could be">
                {#each r.candidates as c (c.id)}
                  <li><a href="#/contacts/{c.id}">{c.name}</a> <span class="muted">{candidateLine(c, board.today())}</span></li>
                {/each}
              </ul>
            {/if}
          </div>
          <div class="choices" role="group" aria-label="Decide about “{r.name}”">
            {#if r.candidates.length}
              <button class="btn" aria-keyshortcuts="a" title="Add to {r.candidates.length === 1 ? r.candidates[0].name : '…'} (a)"
                      aria-haspopup={r.candidates.length > 1 ? 'dialog' : undefined} aria-expanded={r.candidates.length > 1 ? choosing === r.id : undefined}
                      data-chooser={r.candidates.length > 1 ? r.id : undefined}
                      onclick={() => addTo(r)}>{r.candidates.length === 1 ? `Add to ${r.candidates[0].name}` : 'Add to…'}</button>
            {/if}
            <button class="btn" aria-keyshortcuts="n" title="New contact (n)" onclick={() => create(r)}>New contact</button>
            <button class="btn quiet" aria-keyshortcuts="x" title="Ignore (x)" onclick={() => pass(r)}>Ignore</button>
            <button class="btn quiet" aria-keyshortcuts="Shift+X" title="Ignore with a note (Shift X)" aria-expanded={noting === r.id}
                    onclick={() => startNote(r)}>Ignore with a note…</button>
          </div>
          {#if choosing === r.id}
            <!-- The focus moving out of it (Tab past its last candidate) closes it, but not to Add to…, which toggles it. A
                 focus going nowhere is a click (Safari focuses no button it clicks): the window's pointerdown judges that. -->
            <div class="chooser" role="dialog" aria-label="Add “{r.name}” to" bind:this={chooser}
                 onfocusout={(e) => { const to = e.relatedTarget as Element | null; if (to && !to.closest(`.chooser, [data-chooser="${r.id}"]`)) choosing = null; }}>
              {#each r.candidates as c (c.id)}
                <button class="btn" data-candidate onclick={() => add(r, c)}>{c.name} <span class="muted">{candidateLine(c, board.today())}</span></button>
              {/each}
            </div>
          {/if}
          {@render noteForm(r)}
        {:else if row.review.kind === 'merge'}
          {@const r = row.review}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Contact</span>
            <span class="title">{mergeTitle(r)}</span>
            <time class="age" datetime={r.created_at}>{ago(r.created_at, board.now)}</time>
            <p class="by">{r.author}</p>
            <ul class="candidates" aria-label="The two contacts">
              {#each r.contacts as c, i (c?.id ?? i)}
                <!-- made by an agent: a look-alike it created shows -->
                {#if c}<li><a href="#/contacts/{c.id}">{c.name}</a> <span class="muted">{candidateLine(c, board.today())}{#if createdBy(c)}, {createdBy(c)}{/if}</span></li>{/if}
              {/each}
            </ul>
            <!-- An agent's reason, as it wrote it: text, never markup. -->
            <p class="said">{mergeWhy(r)}</p>
          </div>
          <div class="choices" role="group" aria-label="Decide whether {r.contacts.map((c) => c?.name ?? 'a deleted contact').join(' and ')} are one person">
            <button class="btn" aria-keyshortcuts="o" title="Merge… (o)" onclick={() => openMerge(r)}>Merge…</button>
            <button class="btn quiet" aria-keyshortcuts="x" title="Not the same (x)" onclick={() => pass(r)}>Not the same</button>
            <button class="btn quiet" aria-keyshortcuts="Shift+X" title="Not the same, with a note (Shift X)" aria-expanded={noting === r.id}
                    onclick={() => startNote(r)}>Not the same, with a note…</button>
          </div>
          {@render noteForm(r)}
        {:else}
          {@const r = row.review}
          <div class="what decision">
            {@render kindTag(row)}
            <span class="source">Contact</span>
            <span class="title">{changeTitle(r)}</span>
            <time class="age" datetime={r.created_at}>{ago(r.created_at, board.now)}</time>
            <p class="by">{r.author}{#if r.contact} · <a href="#/contacts/{r.contact.id}">{r.contact.name}</a>{/if}</p>
            <ul class="changes" aria-label="What would change">
              {#each r.changes as c (c.field)}
                {@const long = c.field === 'context_md' && !expanded.includes(r.id)}
                <li><span class="field">{FIELD[c.field]}</span> <span class:clamped={long}>{valueText(c.before)}</span> → <span
                  class:clamped={long}>{valueText(c.after)}</span></li>
              {/each}
            </ul>
            {#if r.changes.some((c) => c.field === 'context_md')}
              <button class="link" aria-expanded={expanded.includes(r.id)}
                      onclick={() => (expanded = expanded.includes(r.id) ? expanded.filter((i) => i !== r.id) : [...expanded, r.id])}>
                {expanded.includes(r.id) ? 'Less' : 'More'}</button>
            {/if}
            {#if r.stale}
              <p class="stale">Changed since{#if !r.contact}: the contact is deleted{:else}: {#each r.changes.filter((c) => r.changed_since.includes(c.field)) as c, i (c.field)}{i ? '; ' : ''}now {nowText(c)}{/each}{/if}.
                It can only be dismissed.</p>
            {/if}
          </div>
          <div class="choices" role="group" aria-label="Decide about the change to {r.contact?.name ?? 'a deleted contact'}">
            {#if !r.stale}<button class="btn" aria-keyshortcuts="a" title="Apply (a)" onclick={() => apply(r)}>Apply</button>{/if}
            <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x)" onclick={() => pass(r)}>Dismiss</button>
            <button class="btn quiet" aria-keyshortcuts="Shift+X" title="Dismiss with a note (Shift X)" aria-expanded={noting === r.id}
                    onclick={() => startNote(r)}>Dismiss with a note…</button>
          </div>
          {@render noteForm(r)}
        {/if}
      </li>
    {/each}
  </ul>
  </div>
</div>

<style>
  .page { height: 100%; overflow: auto; background: var(--surface); }
  .body { padding: var(--s3) calc(var(--s6) - var(--s3)) var(--s6); } /* a row's words under the title's (TitleRow's --s6 gutter) */
  .keys { margin: 0; display: flex; gap: 4px; align-items: center; flex-wrap: wrap; color: var(--ink-3); font-size: var(--fs-xs); }
  .empty { margin: var(--s5) var(--s3); }
  .filters { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 var(--s3) var(--s2); }
  .chip { height: 24px; padding: 0 9px; border-radius: 12px; border: 1px solid var(--line-strong); background: none; color: var(--ink-2); font-size: var(--fs-xs); }
  .chip.on { background: var(--accent-soft); border-color: var(--accent); color: var(--ink); }
  .chip .n { margin-left: 2px; font-weight: 600; }
  .stopped { margin: 0 var(--s3) var(--s2); }
  .stopped a { color: inherit; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
  .entry { position: relative; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s4); padding: var(--s2) var(--s3);
           border-radius: var(--radius); }
  .entry:hover { background: var(--hover); }
  .entry.selected { background: var(--accent-soft); }
  /* A row's parts, here and in a held one's (InboxApproval): what it is, then its choices. */
  .entry :global(.what) { flex: 1 1 280px; min-width: 0; display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s2); }
  .entry.full :global(.what) { flex-basis: 100%; } /* a held one's text is read whole: its choices go under it */
  /* Its kind, in the status chip's colours (docs/UI.md rule 23): the accent to approve, --warn needs you, --danger a problem. */
  .entry :global(.kind) { font-size: var(--fs-xs); font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase; color: var(--ink-3); }
  .entry :global(.kind.approve) { color: var(--accent); }
  .entry :global(.kind.needs) { color: var(--warn); }
  .entry :global(.kind.problem) { color: var(--danger); }
  .source { padding: 1px 6px; border-radius: 4px; background: var(--hover); color: var(--ink-2); font-size: var(--fs-xs); font-weight: 600; }
  .entry :global(.title) { min-width: 0; overflow-wrap: anywhere; color: var(--ink); }
  .tag { color: var(--ink-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .entry :global(.age) { color: var(--ink-3); font-size: var(--fs-sm); }
  /* A decision: its question, then who asked and where, what it read, and who it could be, each on a line. */
  .decision p { flex-basis: 100%; margin: 0; overflow-wrap: anywhere; }
  .by { color: var(--ink-3); font-size: var(--fs-sm); }
  .by a { color: var(--accent); }
  .said { white-space: pre-wrap; color: var(--ink-2); }
  .said.clamped { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); font-size: var(--fs-sm); }
  .candidates { flex-basis: 100%; display: grid; gap: 2px; font-size: var(--fs-sm); }
  /* A held change: each field, before → after; a context clipped to three lines until More. */
  .changes { flex-basis: 100%; display: grid; gap: 2px; font-size: var(--fs-sm); }
  .changes li { overflow-wrap: anywhere; white-space: pre-wrap; }
  .changes .field { color: var(--ink-3); }
  .changes .clamped { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .stale { color: var(--ink-2); font-size: var(--fs-sm); }
  .candidates li { overflow-wrap: anywhere; }
  .candidates a { color: inherit; font-weight: 600; }
  .chooser { flex-basis: 100%; display: flex; flex-direction: column; align-items: flex-start; gap: var(--s1); padding: var(--s2);
             border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--raised); }
  .chooser .btn { height: auto; min-height: 28px; text-align: left; white-space: normal; overflow-wrap: anywhere; }
  .note { flex-basis: 100%; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .note label { flex-basis: 100%; font-size: var(--fs-sm); }
  .note .input { flex: 1 1 200px; min-width: 0; }
  .note .hint { order: 1; flex-basis: 100%; font-size: var(--fs-xs); }
  /* The choices stay faint until their row is pointed at, selected or holds the focus (docs/UI.md, Inbox): quiet,
     borderless, in --ink-3, which keeps 4.5:1 (contrast.test.ts) where an opacity wouldn't; the suggested one keeps
     its accent words. A held one's are never faint: it's what posts or sends as you. */
  .entry :global(.choices) { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .entry :global(.choices .btn) { height: 28px; padding: 0 var(--s2); font-size: var(--fs-sm); transition: border-color 120ms var(--ease), color 120ms var(--ease); }
  .entry :global(.choices a.btn) { display: inline-flex; align-items: center; text-decoration: none; }
  .choices .btn.suggested { border-color: var(--accent); color: var(--accent); }
  @media (hover: hover) { /* a finger has no hover to bring them up: on a touch screen they stay as they are */
    .entry:not(:hover, .selected, :focus-within, .full) :global(.choices .btn) { border-color: transparent; background: transparent; color: var(--ink-3); }
    .entry:not(:hover, .selected, :focus-within) .choices .btn.suggested { color: var(--accent); }
  }
  @media (max-width: 760px) {
    .body { padding: var(--s2) var(--s2) var(--s5); }
    .keys { display: none; } /* a phone has no keys to press */
    .entry { padding: var(--s3) var(--s2); border-bottom: 1px solid var(--line); border-radius: 0; }
    .entry :global(.choices .btn) { height: 36px; } /* a finger's target */
  }
</style>
