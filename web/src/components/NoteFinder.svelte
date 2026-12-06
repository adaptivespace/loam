<script lang="ts">
  // The @ finder (ADR 0046), over the chat: a field, All / Notes / Reader / Tasks / Contacts / Agents tabs,
  // the list on the left and the highlighted option's preview on the right; at a phone's width a sheet over the whole
  // chat, without the preview. Notes and the other items are what Ctrl/Cmd+K finds (GET /search's groups); agents only
  // where the @ addresses the message. ↵ picks, ⇧↵ adds and stays open, Tab switches tab, Esc closes. The rules are
  // lib/finder's; Chat.svelte writes what's picked into the message. A passage's panel (`notesOnly`) adds notes alone.
  import { onMount, tick } from 'svelte';
  import type { Agent } from '../lib/agents';
  import { api } from '../lib/api';
  import { ago, HORIZON_NAMES, periodLabel } from '../lib/format';
  import { act, hitKey, hits, itemKey, label, marked, NOTE_TABS, noteKey, options, preview, spoken, TABS, unreadable, type AddedItem, type AddedNote,
    type ItemHit, type NoteHit, type Option, type Tab } from '../lib/finder';
  import { noteUrl, type Note } from '../lib/knowledge';

  type Props = {
    agents: Agent[];
    /** The @ is the message's first word: an agent named there addresses it. */
    addresses: boolean;
    /** The agent the message is for, when known: what it can't read is marked, and can't be added. */
    chosen: Agent | null;
    added: AddedNote[];
    addedItems?: AddedItem[];
    /** Notes only, under the tabs it always had: a passage's panel. */
    notesOnly?: boolean;
    onpick: (o: Option, keep: boolean) => void;
    /** Closed with nothing more to pick: what's typed in the field, and whether to send the message now (Enter). */
    onclose: (query: string, send: boolean) => void;
  };
  let { agents, addresses, chosen, added, addedItems = [], notesOnly = false, onpick, onclose }: Props = $props();

  // The previews of the other kinds, as their own routes give them.
  type Doc = { title: string; author: string | null; site_name: string | null; newsletter: string | null; highlight_count: number;
    highlights_only: boolean; text?: string | null };
  type Marks = { highlights: { id: string; content: string; notes: string }[] };
  type Person = { name: string; company: string | null; role: string | null; context_md: string; last_contact: string | null };

  const tabs = $derived(notesOnly ? NOTE_TABS : TABS);
  let query = $state('');
  let tab = $state<Tab>('all');
  let cursor = $state(0);
  let notes = $state<NoteHit[]>([]);
  let items = $state<ItemHit[]>([]);
  let searched = $state('');
  let refused = $state('');
  let field = $state<HTMLInputElement>();
  const previews = $state<Record<string, unknown>>({});
  let latest = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const listed = $derived(options(tab, query, agents, notes, addresses, chosen, items));
  const current = $derived(listed[Math.min(cursor, listed.length - 1)]);
  const have = $derived(new Set([...added.map(noteKey), ...addedItems.map(itemKey)]));
  const shown = $derived(current?.kind === 'note' ? (previews[noteKey(current.note)] as Note | null | undefined)
    : current?.kind === 'item' ? previews[hitKey(current.item)] : undefined);

  // What your search finds, as the palette asks for it: a moment after you stop typing, the newest answer only.
  $effect(() => {
    const q = query.trim();
    clearTimeout(timer);
    if (!q) return void (++latest, (notes = []), (items = []), (searched = ''));
    timer = setTimeout(async () => {
      const ticket = ++latest;
      try {
        const { groups } = await api.get<{ groups: { kind: string; hits: unknown[] }[] }>(`/search?${new URLSearchParams({ q, limit: '20' })}`);
        if (ticket !== latest) return;
        const found = hits(groups);
        notes = found.notes;
        items = notesOnly ? [] : found.items;
        cursor = 0;
        searched = q;
      } catch {
        if (ticket === latest) (notes = []), (items = []), (searched = q);
      }
    }, 120);
  });

  /** Where the highlighted option's preview comes from: a note's route, or the item's own; a task's is in its hit. */
  function source(o: Option): string | null {
    if (o.kind === 'note') return noteUrl(o.note.vault_id, o.note.path);
    if (o.kind !== 'item') return null;
    const i = o.item;
    if (i.kind === 'article') return `/reading/documents/${i.id}?format=text&max_chars=1200`;
    if (i.kind === 'highlight' && i.document_id) return `/reading/highlights?document_id=${i.document_id}`;
    if (i.kind === 'contact') return `/contacts/${i.id}`;
    return null;
  }

  // The highlighted option's preview, read once: not on a phone, where the sheet has no room for it.
  $effect(() => {
    const o = current;
    const url = o && source(o);
    if (!o || !url || !matchMedia('(min-width: 700px)').matches) return;
    const key = o.kind === 'note' ? noteKey(o.note) : hitKey((o as Extract<Option, { kind: 'item' }>).item);
    if (key in previews) return;
    const wait = setTimeout(() => {
      previews[key] = null;
      api.get<unknown>(url).then((n) => (previews[key] = n)).catch(() => {});
    }, 150);
    return () => clearTimeout(wait);
  });

  $effect(() => {
    if (listed.length) document.getElementById(`find-${cursor}`)?.scrollIntoView({ block: 'nearest' });
  });

  onMount(() => {
    field?.focus();
    return () => clearTimeout(timer);
  });

  function pick(o: Option | undefined, keep: boolean) {
    if (!o) return;
    if (o.kind === 'note' && !o.readable) {
      refused = `@${chosen?.name} has no grant on ${o.note.vault}, so it can’t read “${o.note.title}”`;
      return;
    }
    if (o.kind === 'item' && !o.readable) {
      refused = `${unreadable(chosen?.name ?? '', o.item.kind)}, so it can’t read “${o.item.title}”`;
      return;
    }
    refused = '';
    onpick(o, keep && o.kind !== 'agent');
    if (keep) void tick().then(() => field?.focus());
  }

  async function key(e: KeyboardEvent) {
    if (e.isComposing) return;
    const did = act(e, cursor, listed.length, tab, tabs);
    if (!did) return;
    e.preventDefault();
    e.stopPropagation(); // the chat's own keys (its Escape) aren't this one's
    if (did.do === 'move') cursor = did.to;
    else if (did.do === 'tab') (tab = did.to), (cursor = 0);
    else if (did.do === 'pick') pick(current, did.keep);
    else onclose(query, did.send);
  }

  /** A space after an agent's whole name picks it, where the @ addresses the message: you go on writing there. */
  function typed() {
    cursor = 0;
    refused = '';
    const agent = spoken(query, agents, addresses);
    if (agent) onpick({ kind: 'agent', agent }, false);
  }

  const where = (n: NoteHit) => [n.vault, ...n.path.split('/').slice(0, -1)].join(' / ');
  const id = (o: Option) => (o.kind === 'agent' ? `a${o.agent.id}` : o.kind === 'note' ? noteKey(o.note) : hitKey(o.item));
  const when = (g: NonNullable<ItemHit['goal']>) => (g.horizon ? `${HORIZON_NAMES[g.horizon]} · ${periodLabel(g.horizon, g.period_start)}` : 'Checklist item');
  /** An item's line under its title: where it's from, or when. */
  function about(i: ItemHit): string {
    if (i.kind === 'highlight') return `in ${i.title}`;
    if (i.kind === 'goal' && i.goal) return when(i.goal);
    return '';
  }
  const lead = (text: string | null | undefined) => (text ? preview(text).lead : '');
  /** A preview's line of facts, those there are, a dot between. */
  const line = (...facts: (string | null | undefined | false)[]) => facts.filter(Boolean).join(' · ');
  const placeholder = $derived(notesOnly ? 'A note' : addresses ? 'A note, task, contact or agent' : 'A note, task, contact or article');
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && onclose(query, false)}>
  <div class="finder" role="dialog" aria-modal="true" aria-label={notesOnly ? 'Add a note or agent' : 'Add context or an agent'}>
    <div class="field">
      <span class="at" aria-hidden="true">@</span>
      <input bind:this={field} bind:value={query} onkeydown={key} oninput={typed} aria-label={notesOnly ? 'Find a note or agent' : 'Find something to add, or an agent'}
             role="combobox" aria-expanded={listed.length > 0} aria-controls="find-list" aria-autocomplete="list"
             aria-activedescendant={current ? `find-${Math.min(cursor, listed.length - 1)}` : undefined}
             {placeholder} autocomplete="off" spellcheck="false" />
    </div>
    <div class="tabs" role="tablist" aria-label="Kind">
      {#each tabs as [t, name] (t)}
        <button type="button" role="tab" id="find-tab-{t}" aria-selected={tab === t} aria-controls="find-panel" tabindex="-1" onpointerdown={(e) => e.preventDefault()}
                onclick={() => ((tab = t), (cursor = 0), field?.focus())}>{name}</button>
      {/each}
    </div>
    <div class="body" id="find-panel" role="tabpanel" aria-labelledby="find-tab-{tab}">
      <div id="find-list" class="list" role="listbox" aria-label={tabs.find(([t]) => t === tab)![1]}>
        {#each listed as o, i (id(o))}
          <!-- The option is what you click: an option can't hold a button (its contents are presentational). -->
          <div id="find-{i}" role="option" tabindex="-1" aria-selected={i === cursor} aria-disabled={o.kind !== 'agent' && !o.readable}
               class="option" class:on={i === cursor} onpointerdown={(e) => e.preventDefault()}
               onpointerenter={() => (cursor = i)} onclick={() => pick(o, false)} onkeydown={key}>
            {#if o.kind === 'agent'}
              <span class="t">{#if tab === 'all'}<span class="kind">{label(o)}</span>{/if}<strong>@{o.agent.name}</strong></span>
              {#if o.agent.description}<span class="sub">{o.agent.description}</span>{/if}
            {:else if o.kind === 'note'}
              <span class="t">{#if tab === 'all' && !notesOnly}<span class="kind">{label(o)}</span>{/if}{#each marked(o.note.title, query) as part, n (n)}{#if n % 2}<strong>{part}</strong>{:else}{part}{/if}{/each}</span>
              <span class="sub">{where(o.note)}{#if have.has(noteKey(o.note))} · added{/if}{#if !o.readable} · @{chosen?.name} can’t read {o.note.vault}{/if}</span>
            {:else}
              {@const h = o.item}
              <span class="t">{#if tab === 'all'}<span class="kind">{label(o)}</span>{/if}{#if h.kind === 'highlight' && h.snippet.some((s) => s.trim())}{#each h.snippet as part, n (n)}{#if n % 2}<strong>{part}</strong>{:else}{part}{/if}{/each}{:else}{#each marked(h.title, query) as part, n (n)}{#if n % 2}<strong>{part}</strong>{:else}{part}{/if}{/each}{/if}</span>
              <span class="sub">{line(about(h), have.has(hitKey(h)) && 'added', !o.readable && unreadable(chosen?.name ?? '', h.kind))}</span>
            {/if}
          </div>
        {/each}
        {#if !listed.length}
          <p class="none">{searched ? `Nothing matches “${searched}”` : tab === 'agents' && !addresses ? 'An agent is named at the start of a message'
            : notesOnly || tab === 'notes' ? 'Type the start of a note’s name' : 'Type the start of a title or a name'}</p>
        {/if}
      </div>
      <div class="preview">
        {#if current?.kind === 'note'}
          {@const n = current.note}
          {@const note = shown as Note | null | undefined}
          {@const p = note ? preview(note.text) : null}
          <p class="meta">{where(n)}{#if note?.updated} · edited {ago(note.updated)}{/if}{#if p} · {p.words} words{/if}</p>
          <h3>{n.title}</h3>
          {#if p?.lead}<p class="lead">{p.lead}</p>{:else if n.snippet.some((s) => s.trim())}<p class="lead">{n.snippet.join('')}</p>{/if}
          {#if note?.links.length}<p class="meta">Links to: {note.links.slice(0, 4).map((l) => l.target.split('/').pop()).join(', ')}</p>{/if}
        {:else if current?.kind === 'item'}
          {@const h = current.item}
          {#if h.kind === 'article'}
            {@const doc = shown as Doc | null | undefined}
            <p class="meta">{line(label(current), doc && (doc.newsletter || doc.site_name || doc.author), doc && `${doc.highlight_count} highlight${doc.highlight_count === 1 ? '' : 's'}`)}</p>
            <h3>{h.title}</h3>
            {#if lead(doc?.text)}<p class="lead">{lead(doc?.text)}</p>{:else if h.snippet.some((s) => s.trim())}<p class="lead">{h.snippet.join('')}</p>{/if}
          {:else if h.kind === 'highlight'}
            {@const mark = (shown as Marks | null | undefined)?.highlights.find((x) => x.id === h.id)}
            <p class="meta">Highlight · in {h.title}</p>
            <blockquote class="lead">{mark ? mark.content : h.snippet.join('')}</blockquote>
            {#if mark?.notes}<p class="meta">Your note: {mark.notes}</p>{/if}
          {:else if h.kind === 'goal' && h.goal}
            {@const g = h.goal}
            <p class="meta">{line('Task', when(g), g.start_time && [g.start_time, g.end_time].filter(Boolean).join('–'), g.done_date ? `done ${g.done_date}` : 'open')}</p>
            <h3>{g.title}</h3>
            {#if lead(g.notes_md)}<p class="lead">{lead(g.notes_md)}</p>{/if}
          {:else if h.kind === 'contact'}
            {@const c = shown as Person | null | undefined}
            <p class="meta">{line('Contact', c && [c.role, c.company].filter(Boolean).join(', '), c?.last_contact && `last in touch ${c.last_contact}`)}</p>
            <h3>{h.title}</h3>
            {#if lead(c?.context_md)}<p class="lead">{lead(c?.context_md)}</p>{:else if c}<p class="meta">Nothing kept about them yet.</p>{/if}
          {/if}
          {#if !current.readable}<p class="meta">{unreadable(chosen?.name ?? '', h.kind)}: it can’t be added.</p>{/if}
        {:else if current?.kind === 'agent'}
          <h3>@{current.agent.name}</h3>
          {#if current.agent.description}<p class="lead">{current.agent.description}</p>{/if}
          <p class="meta">Picking it sends this message to @{current.agent.name}.</p>
        {/if}
      </div>
    </div>
    {#if refused}<p class="refused" role="alert">{refused}</p>{/if}
    <p class="keys"><span><kbd>↵</kbd> add</span><span><kbd>⇧</kbd><kbd>↵</kbd> add and keep open</span><span><kbd>Tab</kbd> kind</span><span class="esc"><kbd>Esc</kbd> close</span></p>
  </div>
</div>

<style>
  .scrim { position: absolute; inset: 0; z-index: 20; background: var(--scrim); display: grid; place-items: start center; padding: var(--s5) var(--s6) 0; }
  .finder { width: min(100%, 720px); height: min(460px, 100% - var(--s5)); display: flex; flex-direction: column; background: var(--raised);
            border-radius: 12px; box-shadow: var(--shadow); overflow: hidden; animation: pop 140ms var(--ease); }
  @keyframes pop { from { opacity: 0; translate: 0 -6px; } }
  @media (prefers-reduced-motion: reduce) { .finder { animation: none; } }
  .field { flex: none; display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s3); }
  .at { font-weight: 600; font-size: var(--fs-lg); color: var(--accent); }
  input { flex: 1; min-width: 0; min-height: 36px; border: 0; outline: none; background: none; font: inherit; font-size: var(--fs-lg); color: var(--ink); }
  /* Six tabs: a row of their own under the field, scrolled sideways on a phone rather than wrapped. */
  .tabs { flex: none; display: flex; gap: 2px; margin: 0 var(--s3) var(--s2); padding: 2px; border-radius: 7px; background: var(--hover);
          overflow-x: auto; scrollbar-width: none; align-self: flex-start; max-width: calc(100% - 2 * var(--s3)); }
  .tabs button { flex: none; border: 0; background: transparent; padding: 4px 9px; border-radius: 5px; font: inherit; font-size: var(--fs-sm); color: var(--ink-2); cursor: pointer; }
  .tabs button[aria-selected='true'] { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(30 25 15 / 0.12); }
  .body { flex: 1; min-height: 0; display: flex; border-top: 1px solid var(--line); }
  .list { flex: 0 0 300px; min-width: 0; overflow-y: auto; padding: var(--s1); border-right: 1px solid var(--line); }
  .option { display: flex; flex-direction: column; gap: 2px; padding: var(--s2) var(--s3); border-radius: 7px; cursor: pointer; outline: none; }
  .option.on { background: var(--accent-soft); }
  .option[aria-disabled='true'] .t { color: var(--ink-3); }
  .t { overflow-wrap: anywhere; }
  .kind { display: inline-block; margin-right: 6px; padding: 0 5px; border-radius: 4px; background: var(--hover); color: var(--ink-2);
          font-size: var(--fs-xs); font-weight: 500; vertical-align: 1px; }
  .sub { font-size: var(--fs-sm); color: var(--ink-3); overflow-wrap: anywhere; }
  .sub:empty { display: none; }
  .none { margin: 0; padding: var(--s3); color: var(--ink-3); }
  .preview { flex: 1; min-width: 0; overflow-y: auto; padding: var(--s3) var(--s4); }
  .preview h3 { margin: 0 0 var(--s2); font-family: var(--serif); font-weight: 500; font-size: var(--fs-xl); }
  .meta { margin: 0 0 var(--s1); font-size: var(--fs-sm); color: var(--ink-3); overflow-wrap: anywhere; }
  .lead { margin: 0 0 var(--s2); font-family: var(--serif); line-height: 1.5; color: var(--ink-2); overflow-wrap: anywhere; }
  blockquote.lead { padding-left: var(--s3); border-left: 3px solid var(--accent-soft); }
  .refused { flex: none; margin: 0; padding: var(--s2) var(--s3); border-top: 1px solid var(--line); color: var(--danger); font-size: var(--fs-sm); }
  .keys { flex: none; margin: 0; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); padding: var(--s2) var(--s3); border-top: 1px solid var(--line);
          font-size: var(--fs-xs); color: var(--ink-3); }
  .keys kbd { padding: 0 4px; }
  .esc { margin-left: auto; }
  /* A phone: a sheet over the whole chat, its keyboard below (the chat stops above it), no room for a preview. */
  @media (max-width: 699px) {
    .scrim { padding: 0; place-items: stretch; }
    .finder { width: 100%; height: 100%; border-radius: 0; }
    .list { flex: 1; border-right: 0; }
    .preview, .keys { display: none; }
  }
</style>
