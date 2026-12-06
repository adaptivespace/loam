<script lang="ts">
  // The panel beside a note about a passage of it (ADR 0046, the mockup's version B): the passage pinned as a
  // quote, the conversation about it, which is a chat (it's in Chat too), and a composer. An answer is a message; an
  // edit is a card with the passage's change, Apply to note (your write, loam/passage.py) and Copy. The agent is your
  // chief of staff unless you pick another in the header; "+ whole note" adds the note as a copy, and @ adds others
  // (NoteFinder, over the note). At a phone's width the panel is a sheet over the whole page. The rules are lib/passage's.
  // About the whole note (no range): its quote is the note's title, "+ whole note" is on from the start (the server
  // sends the copy whatever it says), and a note too long to change whole says that edits need a selection.
  // Ask only: a note no change may be applied to (a vault loam only reads, an append-only note) says so in the
  // composer, from the start; its agent isn't offered a change (loam/passage.py `proposable`).
  import { onMount, tick, untrack } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { agentStore } from '../lib/agentstore.svelte';
  import { api, HttpError } from '../lib/api';
  import { addressable, needsPoll, onItsWay, open, retryable, turnLabel, type Message, type Thread } from '../lib/chat';
  import { closed, noteKey, opens, putNote, spotAt, type AddedNote, type Option, type Spot } from '../lib/finder';
  import type { Note } from '../lib/knowledge';
  import { renderMarkdown } from '../lib/markdown';
  import { applyBlocked, askOnly, changeOf, trimmed, type Anchor } from '../lib/passage';
  import { toast } from '../lib/toasts.svelte';
  import NoteFinder from './NoteFinder.svelte';

  type Props = {
    note: Note;
    /** The passage: for a new chat, the selection's; an open chat's own comes with it. */
    anchor: Anchor;
    /** The chat's id, once there is one. */
    chat: string | null;
    onclose: () => void;
    /** The chat was made: its id, for the address. */
    onstarted: (id: string) => void;
    /** The chat's anchor as it is now (an applied change moves it). */
    onanchor: (a: Anchor) => void;
    /** A change was applied: the note as it is now. */
    onapplied: (n: Note) => void;
    /** The note changed since the change was proposed, and the passage isn't there once: the two to show, and the change. */
    onconflict: (c: { theirs: Note; proposed: string; text: string }) => void;
    /** Before Apply: what you typed in the note committed; a reason not to apply, or null. */
    ready: () => Promise<string | null>;
  };
  let { note, anchor, chat, onclose, onstarted, onanchor, onapplied, onconflict, ready }: Props = $props();

  const POLL_MS = 2500;
  let thread = $state<Thread | null>(null);
  let text = $state('');
  let notes = $state<AddedNote[]>([]);
  let whole = $state(false);
  let finding = $state<Spot | null>(null);
  let picked = $state<number | null>(null); // the agent you picked in the header, if you did
  let busy = $state(false);
  let problem = $state('');
  let box = $state<HTMLTextAreaElement>();
  let scroller = $state<HTMLElement>();
  const html = new Map<string, string>();
  let root = $state<HTMLElement>();
  const sheet = new MediaQuery('(max-width: 760px)'); // a phone: a modal sheet over the whole page, the focus kept in it

  const agents = $derived(addressable(agentStore.list));
  const passage = $derived(thread?.anchor ?? anchor);
  const wholeNote = $derived(passage.from === null);
  const about = $derived(wholeNote ? 'About this note' : 'About this passage');
  const only = $derived(askOnly(passage)); // no change may be applied to it
  // Who answers: the one you picked, else the chat's own agent once there's a chat, else your chief of staff, else the
  // first you may talk to.
  const agentId = $derived([picked, thread?.agent_id, agentStore.chief].find((id) => id != null && agents.some((a) => a.id === id)) ?? agents[0]?.id ?? null);
  const chosen = $derived(agents.find((a) => a.id === agentId) ?? null);
  const following = $derived(thread && open(thread.messages) ? thread.id : null);
  const failed = $derived(thread ? retryable(thread.messages) : null);
  const md = (m: Message, text: string) => html.get(`${m.id} ${text}`) ?? html.set(`${m.id} ${text}`, renderMarkdown(text)).get(`${m.id} ${text}`)!;

  // The chat, when there is one: loaded when it opens, and fresh whenever the panel is for another.
  $effect(() => {
    const id = chat;
    untrack(() => {
      if (!id) return void (thread = null);
      if (thread?.id !== id) void load(id);
    });
  });

  // While a turn is on its way, its events stream, as Chat follows one; asked every few seconds when that's silent.
  $effect(() => {
    const id = following;
    if (!id) return;
    const stream = typeof EventSource === 'undefined' ? null : new EventSource(`/ui/api/chat/conversations/${id}/events`);
    let heard = Date.now() - 15_000;
    stream?.addEventListener('message', (e) => {
      heard = Date.now();
      if (chat === id) void shown(JSON.parse(e.data) as Thread);
    });
    stream?.addEventListener('ping', () => (heard = Date.now()));
    stream?.addEventListener('end', () => stream.close());
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible' && needsPoll(stream?.readyState ?? null, heard, Date.now())) void load(id);
    }, POLL_MS);
    return () => {
      clearInterval(timer);
      stream?.close();
    };
  });

  onMount(() => {
    void agentStore.load().catch(() => {}); // your chief of staff as it is now
    void tick().then(() => box?.focus());
  });

  async function shown(got: Thread) {
    const grew = got.messages.length !== thread?.messages.length;
    thread = got;
    if (got.anchor) onanchor(got.anchor);
    if (grew) {
      await tick();
      scroller?.scrollTo({ top: scroller.scrollHeight });
    }
  }

  async function load(id: string) {
    try {
      const got = await api.get<Thread>(`/chat/conversations/${id}`);
      if (chat === id) await shown(got);
    } catch (err) {
      if (chat === id) problem = err instanceof HttpError && err.status === 404 ? 'This chat no longer exists.' : 'Couldn’t load this chat.';
    }
  }

  const sending = () => [...notes, ...(whole ? [{ vault_id: note.vault_id, path: note.path, title: note.title }] : [])]
    .filter((n, i, all) => all.findIndex((o) => noteKey(o) === noteKey(n)) === i).map(({ vault_id, path }) => ({ vault_id, path }));

  async function send() {
    const words = text.trim();
    if (!words || busy || agentId === null) return;
    busy = true;
    problem = '';
    try {
      if (!thread) {
        const { vault_id, path, from, to, passage: said, etag } = anchor;
        const made = await api.post<Thread>('/chat/conversations', { agent_id: agentId, text: words, notes: sending(),
          anchor: from === null ? { vault_id, path, etag } : { vault_id, path, from, to, passage: said, etag } });
        await shown(made);
        onstarted(made.id);
      } else {
        const id = thread.id;
        await shown(await api.post<Thread>(`/chat/conversations/${id}/messages`,
          { text: words, notes: sending(), ...(agentId !== thread.agent_id ? { agent_id: agentId } : {}) }));
      }
      text = '';
      notes = [];
      whole = false;
    } catch (err) {
      problem = err instanceof Error ? err.message : 'Couldn’t send it.';
    } finally {
      busy = false;
    }
  }

  async function apply(m: Message) {
    busy = true;
    problem = '';
    try {
      const not = await ready();
      if (not) return void (problem = not);
      const got = await api.post<{ note: Note; conversation: Thread }>(`/chat/messages/${m.id}/apply`);
      await shown(got.conversation);
      onapplied(got.note);
      toast('Applied to the note');
    } catch (err) {
      const body = err instanceof HttpError ? err.body : undefined;
      if (err instanceof HttpError && err.status === 409 && body?.note) onconflict({ theirs: body.note as Note, proposed: String(body.proposed ?? ''), text: m.proposal?.text ?? '' });
      else problem = err instanceof Error ? err.message : 'Couldn’t apply it.';
      if (thread) void load(thread.id);
    } finally {
      busy = false;
    }
  }

  async function act(path: string) {
    busy = true;
    try {
      await shown(await api.post<Thread>(path));
    } catch (err) {
      problem = err instanceof Error ? err.message : 'Try again.';
    } finally {
      busy = false;
    }
  }

  function copy(words: string) {
    navigator.clipboard.writeText(words).then(() => toast('Copied'), () => toast('Couldn’t copy it', { tone: 'error' }));
  }

  /** An @ typed at the start of a word opens the finder: notes only, as the agent is picked in the header. */
  function typed(e: Event) {
    const t = e.currentTarget as HTMLTextAreaElement;
    const at = opens(t.value, t.selectionStart ?? 0, (e as InputEvent).inputType?.startsWith('insert') ?? true);
    if (at !== null) finding = spotAt(at);
  }

  function resume(caret: number) {
    finding = null;
    void tick().then(() => {
      box?.focus();
      box?.setSelectionRange(caret, caret);
    });
  }

  function found(o: Option, keep: boolean) {
    if (!finding || o.kind !== 'note') return;
    const { vault_id, path, title } = o.note;
    if (!notes.some((n) => noteKey(n) === noteKey(o.note))) notes = [...notes, { vault_id, path, title }];
    const put = putNote(text, finding, title);
    text = put.text;
    finding = put.spot;
    if (!keep) {
      const done = closed(text, finding, '');
      text = done.text;
      resume(done.caret);
    }
  }

  function unfound(query: string, andSend: boolean) {
    if (!finding) return;
    const done = closed(text, finding, query);
    text = done.text;
    resume(done.caret);
    if (andSend) void send();
  }

  function keydown(e: KeyboardEvent) {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void send();
    }
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape' && !finding && !e.defaultPrevented) {
      e.preventDefault();
      onclose();
    } else if (e.key === 'Tab' && sheet.current && !finding && root) { // the sheet is modal: Tab goes round inside it
      const all = [...root.querySelectorAll<HTMLElement>('button, select, textarea, input, a[href], [tabindex]:not([tabindex="-1"])')]
        .filter((el) => !(el as HTMLButtonElement).disabled && el.offsetParent !== null);
      const [first, last] = [all[0], all.at(-1)];
      if (e.shiftKey && document.activeElement === first) (e.preventDefault(), last?.focus());
      else if (!e.shiftKey && document.activeElement === last) (e.preventDefault(), first?.focus());
    }
  }
</script>

<!-- Beside the note, complementary; on a phone a modal sheet. Esc closes it from wherever in it the focus is. -->
<div class="panel" bind:this={root} data-passage-panel role={sheet.current ? 'dialog' : 'complementary'} aria-modal={sheet.current || undefined}
     aria-label={about} tabindex="-1" onkeydown={onKey}>
  <header>
    <strong>{about}</strong>
    <span class="tools">
      <select class="agent" value={agentId} onchange={(e) => (picked = Number(e.currentTarget.value))} aria-label="Agent" title="Who answers: your chief of staff, unless you pick another">
        {#each agents as a (a.id)}<option value={a.id}>@{a.name}</option>{/each}
      </select>
      <button class="close" type="button" aria-label="Close panel" onclick={onclose}>×</button>
    </span>
  </header>

  <div class="scroll" bind:this={scroller}>
    {#if wholeNote}
      <blockquote class="quote">Whole note: {note.title}</blockquote>
      {#if passage.passage === null && !only}<p class="note" role="note">Edits need a selection: select the part to change in the note and press ⌘J. Questions work on the whole note.</p>{/if}
    {:else}
      <blockquote class="quote"><span class="n" aria-hidden="true">1</span><span class="sr-only">Passage 1: </span>“{passage.passage}”</blockquote>
    {/if}
    {#if thread}
      <ol class="messages" aria-live="polite">
        {#each thread.messages as m (m.id)}
          {#if m.author_id === 0}
            <li class="mine">
              <div class="bubble">{m.text}</div>
              {#if m.notes?.length}
                <ul class="chips sent" aria-label="Notes">
                  {#each m.notes as n (n.id)}<li class="chip" class:moved={n.moved || n.hidden}>▤ {n.title}</li>{/each}
                </ul>
              {/if}
            </li>
          {:else}
            <li class="reply" aria-busy={onItsWay(m)}>
              <span class="who">@{m.author}</span>
              {#if m.state === 'done'}
                <div class="md">{@html md(m, m.text)}</div>
              {:else if m.state === 'failed'}
                <p class="failed"><strong>Failed:</strong> {m.error}</p>
                {#if failed?.id === m.id}<button class="btn" onclick={() => act(`/chat/messages/${m.id}/retry`)} disabled={busy}>Retry</button>{/if}
              {:else}
                {#if m.partial}<div class="md">{@html md(m, m.partial)}</div>{/if}
                <p class="pending">{turnLabel(m)} <button class="btn quiet" onclick={() => act(`/chat/messages/${m.id}/stop`)} disabled={busy}>Stop</button></p>
              {/if}
              {#if m.proposal}
                {@const p = m.proposal}
                {@const why = applyBlocked(p, passage)}
                {@const d = !p.applied && p.etag === passage.etag ? changeOf(passage.passage ?? '', p.text) : null}
                <section class="card" aria-label="Proposed change">
                  <p class="head">Change to {wholeNote ? 'the note' : 'passage 1'}{#if p.applied} · applied{/if}</p>
                  <p class="change">{#if d}{trimmed(d.head)}{#if d.out}<del><span class="sr-only">Taken out: </span>{d.out}</del>{/if}{#if d.in}<ins><span class="sr-only">Put in: </span>{d.in}</ins>{/if}{trimmed(d.tail, true)}{:else}<ins>{p.text}</ins>{/if}</p>
                  <div class="actions">
                    <button class="btn primary" onclick={() => apply(m)} disabled={!!why || busy} aria-describedby={why ? `why-${m.id}` : undefined}>Apply to note</button>
                    <button class="btn" onclick={() => copy(p.text)}>Copy</button>
                  </div>
                  {#if why}<p class="why" id="why-{m.id}">{why}</p>{/if}
                </section>
              {/if}
            </li>
          {/if}
        {/each}
      </ol>
    {/if}
  </div>

  {#if finding}
    <NoteFinder agents={agentStore.list} addresses={false} {chosen} added={notes} notesOnly onpick={found} onclose={unfound} />
  {/if}
  <form class="composer" onsubmit={(e) => { e.preventDefault(); void send(); }}>
    {#if thread?.restricted}<p class="note">{thread.level === 'private' ? 'Private' : 'Restricted'}: only agents that read {thread.level ?? 'restricted'} data answer here.</p>{/if}
    {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
    <div class="box">
      <textarea bind:this={box} bind:value={text} rows="2" maxlength="20000" aria-label={wholeNote ? 'Ask about the note' : 'Ask about the passage'} aria-haspopup="dialog"
                placeholder={only ? 'Ask about it… @ adds a note' : 'Ask, or tell it what to change… @ adds a note'} onkeydown={keydown} oninput={typed}></textarea>
      <div class="chips">
        {#if wholeNote}
          <button type="button" class="chip plain" aria-pressed="true" disabled title="The whole note goes with your first message, as a copy the agent reads">✓ whole note</button>
        {:else}
          <span class="chip plain" title={only ? 'The passage you’re asking about' : 'The passage: the only text the agent may change'}>◎ Passage 1</span>
          <button type="button" class="chip plain" aria-pressed={whole} onclick={() => (whole = !whole)}
                  title="Send the whole note with your message, as a copy the agent reads">{whole ? '✓ whole note' : '+ whole note'}</button>
        {/if}
        {#each notes as n, i (noteKey(n))}
          <span class="chip">▤ {n.title}<button type="button" class="x" aria-label="Remove {n.title}" onclick={() => (notes = notes.filter((_, j) => j !== i))}>×</button></span>
        {/each}
        <button class="send" type="submit" disabled={busy || !text.trim() || agentId === null} aria-label="Send"><kbd>↵</kbd></button>
      </div>
    </div>
    <p class="hint">{#if only}{only} It reads the notes you name.{:else}{wholeNote ? (passage.passage === null ? 'Edits need a selection' : 'The agent can change the whole note') : 'The agent can only change passage 1'}; it reads the notes you name.{/if}</p>
  </form>
</div>

<style>
  .panel { flex: 0 0 380px; max-width: 400px; min-height: 0; display: flex; flex-direction: column; border-left: 1px solid var(--paper-line);
    background: var(--raised); color: var(--ink); font: 400 var(--fs-md) / 1.5 var(--font); }
  header { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); padding: var(--s3) var(--s4); border-bottom: 1px solid var(--line); }
  .tools { display: flex; align-items: center; gap: var(--s1); }
  .agent { height: 28px; max-width: 160px; padding: 0 var(--s2); border: 1px solid var(--line); border-radius: 6px; background: var(--surface); color: inherit; font: 500 var(--fs-sm) var(--font); }
  .close { width: 32px; height: 32px; border: 0; border-radius: var(--radius); background: none; color: var(--ink-2); font-size: 20px; line-height: 1; }
  .close:hover { background: var(--hover); }
  .scroll { flex: 1; min-height: 0; overflow: auto; padding: var(--s3) var(--s4); display: flex; flex-direction: column; gap: var(--s3); }
  .quote { margin: 0; padding: var(--s2) var(--s3); border-radius: 8px; background: var(--accent-soft); font: 400 var(--read-sm, 15.5px) / 1.5 var(--serif); color: var(--ink-2);
    display: -webkit-box; -webkit-line-clamp: 5; line-clamp: 5; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
  .n { display: inline-grid; place-items: center; width: 18px; height: 18px; margin-right: 6px; border-radius: 50%; background: var(--accent); color: var(--accent-ink);
    font: 600 10.5px / 1 var(--font); vertical-align: 1px; }
  ol, ul { list-style: none; margin: 0; padding: 0; }
  .messages { display: flex; flex-direction: column; gap: var(--s3); }
  .mine { align-self: flex-end; max-width: 85%; display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
  .bubble { padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: 10px; background: var(--surface); white-space: pre-wrap; overflow-wrap: anywhere; }
  .reply { display: flex; flex-direction: column; gap: var(--s1); min-width: 0; }
  .who { font-size: var(--fs-sm); font-weight: 600; color: var(--accent); }
  .md { overflow-wrap: anywhere; }
  .md :global(p) { margin: 0 0 0.6em; }
  .md :global(p:last-child) { margin-bottom: 0; }
  .md :global(pre) { overflow: auto; padding: var(--s2); border-radius: var(--radius); background: var(--hover); }
  .failed { margin: 0; color: var(--danger); }
  .pending { margin: 0; color: var(--ink-3); display: flex; align-items: center; gap: var(--s2); }
  .card { border: 1px solid var(--line-strong, var(--line)); border-radius: 10px; background: var(--surface); overflow: hidden; }
  .card .head { margin: 0; padding: var(--s2) var(--s3); border-bottom: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-3); }
  .change { margin: 0; padding: var(--s2) var(--s3); font: 400 16px / 1.5 var(--serif); white-space: pre-wrap; overflow-wrap: anywhere; }
  del { color: var(--ink-3); text-decoration-color: var(--danger); }
  ins { text-decoration: none; background: var(--accent-soft); color: var(--ink); border-bottom: 1.5px solid var(--accent); }
  .card .actions { display: flex; gap: var(--s2); padding: var(--s2) var(--s3) var(--s3); }
  .why { margin: 0; padding: 0 var(--s3) var(--s3); font-size: var(--fs-sm); color: var(--ink-3); }
  .composer { position: relative; padding: var(--s3) var(--s4) var(--s4); border-top: 1px solid var(--line); }
  .box { border: 1px solid var(--line-strong, var(--line)); border-radius: 10px; background: var(--surface); padding: var(--s2) var(--s3); }
  .box:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
  textarea { width: 100%; border: 0; background: none; color: inherit; font: inherit; resize: none; outline: none; padding: 0; }
  .chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: var(--s1); }
  .chip { display: inline-flex; align-items: center; gap: 4px; padding: 1px 9px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); font-size: var(--fs-sm); font-weight: 500; }
  .chip.plain { border: 1px solid var(--line); background: none; color: var(--ink-2); font-weight: 400; }
  button.chip.plain[aria-pressed='true'] { border-color: var(--accent); color: var(--accent); }
  .chip.moved { background: var(--hover); color: var(--ink-3); }
  .x { border: 0; background: none; color: inherit; padding: 0 0 0 2px; font-size: 14px; line-height: 1; }
  .send { margin-left: auto; border: 0; background: none; padding: 0; color: var(--ink-3); }
  .send:not(:disabled):hover kbd { border-color: var(--accent); color: var(--accent); }
  .sent { justify-content: flex-end; }
  .hint, .note { margin: var(--s2) 2px 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .problem { margin: 0 0 var(--s2); color: var(--danger); font-size: var(--fs-sm); }
  /* A phone: a sheet over the whole page, the tab bar too; the finder in it a sheet of its own. */
  @media (max-width: 760px) {
    .panel { position: fixed; inset: 0; z-index: 40; max-width: none; border-left: 0; }
  }
</style>
