<script lang="ts">
  // Chat (ADR 0020): your conversations with agents at #/chat, a new one at #/chat/new (it starts with @name; in an
  // open chat, a message that does hands that turn to the agent it names),
  // one at #/chat/<id>, opened at one of its messages at #/chat/<id>?m=<message> (a search hit's). A
  // list-and-detail page (docs/UI.md rules 6–10, Chat): ListPane's list beside the conversation, folded below 860 px. Each
  // message you send is a turn: a run of the agent answers it. While a turn is on its way the page follows the chat's
  // events stream, which sends it again whenever it changes, what the agent has written so far included, and
  // asks every few seconds itself when there's no stream or it falls silent. A turn on its way can be stopped. Replies
  // are the agent's Markdown, sanitised (lib/markdown). Files go with a message: the Attach button, or dropped
  // anywhere on the open chat; they're listed under the message, each a download. @ at the start of a word opens the
  // finder over the chat (NoteFinder): a note, a task, a contact, a Reader document or a highlight picked goes
  // with the message as context, a chip on it; an agent
  // picked where the @ starts the message addresses it, as completing @name did. A chat about a passage of a note
  // links back to the note, its panel open and the passage marked; a change its agent proposed is applied there.
  // Archive (ADR 0020's amendment) puts a chat away from its header, with Undo: it leaves the list for its
  // Archived (ChatList), opens as any chat, and your message in it brings it back. Delete asks first, in ConfirmDialog.
  // Groups: the list's sections (ChatList); a group's New chat in this group opens #/chat/new?group=<id>, and
  // the chat is made in that group.
  import { onMount, tick, untrack } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { agentStore } from '../lib/agentstore.svelte';
  import { api, HttpError } from '../lib/api';
  import { addFiles, addressee, answering, changeLabel, changesKey, chatRoute, handsOff, levelWords, messageBody, named, needsPoll, onItsWay, open, replyDetails, retryable,
    turnLabel, type Change, type Conversation, type Group, type Listed, type Message, type Thread } from '../lib/chat';
  import { addressing, closed, itemKey, itemTitle, noteKey, opens, putAgent, putNote, spotAt, type AddedItem, type AddedNote, type ItemKind, type Option,
    type Spot } from '../lib/finder';
  import { board } from '../lib/board.svelte';
  import { fileSize, stamp } from '../lib/format';
  import { noteHref, passageHref } from '../lib/knowledge';
  import { renderMarkdown } from '../lib/markdown';
  import { openFound } from '../lib/reveal';
  import { toast } from '../lib/toasts.svelte';
  import ActionOverlay from './ActionOverlay.svelte';
  import ChatList, { archiveChats } from './ChatList.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import Icon, { type IconName } from './Icon.svelte';
  import ListPane from './ListPane.svelte';
  import type { Goal } from '../lib/store.svelte';
  import NoteFinder from './NoteFinder.svelte';

  const POLL_MS = 2500;
  const STALE_GRACE_MS = 15_000; // with lib/chat's STALE_MS (20 s), the stream has 5 s to say something first
  // Room to type beside the conversation: not a phone, whose keyboard would cover it as the composer took the focus.
  const roomy = new MediaQuery('(min-width: 700px)', true);
  const phone = new MediaQuery('(max-width: 760px)', false); // the composer's hint, short where its long one would wrap
  let hash = $state(location.hash);
  const route = $derived(chatRoute(hash));
  let list = $state<Conversation[] | null>(null);
  let archivedCount = $state(0); // how many of Ungrouped's are archived: its Archived (N)
  let groups = $state<Group[]>([]); // your groups, in the list's order
  let selected = $state(0); // how many the list has selected: its bar, which the + would cover on a phone
  let thread = $state<Thread | null>(null);
  // Its level: what it holds now, and whom it may be addressed to, which a reply on its way counts at its agent's
  // clearance. When only that reply raises it, the page says so as pending ("private while Assistant answers").
  const reach = $derived(thread?.level ?? (thread?.restricted ? 'restricted' : 'standard'));
  const held = $derived(thread?.level_settled ?? reach);
  const pending = $derived(reach !== held ? reach : null);
  /** What put it at `held`, in plain words, after its level: " (a reply read your contacts)"; '' when the server says none. */
  const because = $derived(thread?.level_why ? ` (${thread.level_why})` : '');
  const who = $derived(thread ? answering(thread.messages) : undefined);
  let changes = $state<Record<string, Change[]>>({}); // what each reply's run created or changed, by message id
  let root = $state<HTMLElement>();
  let text = $state('');
  let files = $state<File[]>([]); // to send with your next message
  let dragging = $state(false);
  let picker = $state<HTMLInputElement>();
  // Files added while a new chat's first message uploaded, for that chat once it opens. Not state: the route's effect
  // reads it once, and mustn't run again for it.
  let carried: { id: string; files: File[] } | null = null;
  let notes = $state<AddedNote[]>([]); // to send with your next message
  let items = $state<AddedItem[]>([]); // and the other items
  let finding = $state<Spot | null>(null); // the @ finder is open, writing here in your message
  let problem = $state('');
  let busy = $state(false);
  let renaming = $state<string | null>(null);
  let confirming = $state(false);
  let flashed = $state<string | null>(null); // the message a search hit opened the chat at
  let box = $state<HTMLTextAreaElement>();
  let scroller = $state<HTMLElement>();
  let titleBox = $state<HTMLInputElement>();
  let renameButton = $state<HTMLButtonElement>();
  let chats = $state<HTMLElement>();
  let toList = false; // after a delete: the list takes the focus once it shows, not <body>
  let composerH = $state(0); // the composer's height: the action overlay's + sits above it while a chat is open
  // Every load of the open chat and every write to it bumps this: an answer that isn't the newest is dropped, so a slow
  // poll never undoes what you just sent, nor fills the page with a chat you've left.
  let seq = 0;
  const html = new Map<string, string>(); // a done reply never changes: its Markdown is rendered once, not every poll
  // What an agent has written so far changes as it writes (at most once a second, as the runner sends it): rendered
  // again only when it did.
  const drafts = new Map<string, { text: string; html: string }>();

  // The agent your message is for: the one its @name names (a new chat's, a hand-off's), else the chat's own.
  const chosen = $derived(route.view === 'new' || handsOff(text) ? named(text, agentStore.list)
    : (agentStore.list.find((a) => a.id === thread?.agent_id) ?? null));
  const failed = $derived(thread ? retryable(thread.messages) : null);
  const askChanges = $derived(changesKey(thread));
  // The chat to follow while a turn of it is on its way: its id alone, so following doesn't start again at each change.
  const following = $derived(thread && open(thread.messages) ? thread.id : null);

  const fail = (err: unknown, what: string) => toast(err instanceof HttpError ? err.message : what, { tone: 'error' });

  async function loadList() {
    try {
      const got = await api.get<Listed>('/chat/conversations');
      list = got.conversations;
      archivedCount = got.archived_ungrouped;
      groups = got.groups;
    } catch (err) {
      fail(err, 'Couldn’t load your chats');
    }
  }

  const showing = (id: string) => {
    const r = chatRoute(location.hash);
    return r.view === 'open' && r.id === id;
  };
  const md = (id: string, text: string) => html.get(id) ?? html.set(id, renderMarkdown(text)).get(id)!;
  function draft(id: string, text: string) {
    const kept = drafts.get(id);
    if (kept?.text === text) return kept.html;
    const made = { text, html: renderMarkdown(text) };
    drafts.set(id, made);
    return made.html;
  }

  /** The chat as an answer or the events stream has it. It scrolls to the end when it opens or a message came; when a
   *  turn moves on or its agent writes more, only if you were at the end already, so the agent's reply never pulls you
   *  away from what you're reading, its end included. */
  async function show(id: string, got: Thread, at?: string) {
    const same = thread?.id === id ? thread : null;
    const grew = !same || got.messages.length !== same.messages.length;
    const before = new Map(same?.messages.map((m) => [m.id, `${m.state} ${m.partial ?? ''}`]));
    const moved = got.messages.some((m) => before.get(m.id) !== `${m.state} ${m.partial ?? ''}`);
    const stick = !!scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    thread = got;
    if (at) await reveal(id, at);
    else if (grew || (moved && stick)) await toBottom();
  }

  async function loadThread(id: string, quiet = false, at?: string) {
    const n = ++seq;
    try {
      const got = await api.get<Thread>(`/chat/conversations/${id}`);
      if (n !== seq || !showing(id)) return; // a newer answer came, or you've moved on
      await show(id, got, at);
    } catch (err) {
      if (n !== seq || !showing(id)) return;
      if (err instanceof HttpError && err.status === 404) {
        thread = null;
        location.replace('#/chat');
        if (!quiet) toast('That chat no longer exists');
      } else if (!quiet) fail(err, 'Couldn’t load this chat');
    }
  }

  async function toBottom() {
    await tick();
    scroller?.scrollTo({ top: scroller.scrollHeight });
  }

  /** A search hit's message: in view and flashed, or, gone meanwhile, the chat's end. Then the address is the
   *  chat's again, so the same hit opens it there again.
   *  staff-engineer: the new address runs the route's effect once more: one more load of the chat and the list, which
   *  finds nothing new to scroll to. Keeping `?m=` out of that effect would take a second one, for one request. */
  async function reveal(id: string, at: string) {
    await tick();
    const li = document.getElementById(`m-${at}`);
    if (li) {
      li.scrollIntoView({ block: 'center' });
      flashed = at;
      setTimeout(() => flashed === at && (flashed = null), 1600);
    } else await toBottom();
    history.replaceState(history.state, '', `#/chat/${id}`);
    hash = location.hash;
  }

  onMount(() => {
    const onHash = () => (hash = location.hash);
    window.addEventListener('hashchange', onHash);
    // A file dropped beside the open chat (the list, the composer's edge) would open in the tab, and the page and your
    // draft would go: anywhere on this page, a drop of files is the chat's or nothing.
    const keep = (e: DragEvent) => { if (withFiles(e)) e.preventDefault(); };
    window.addEventListener('dragover', keep);
    window.addEventListener('drop', keep);
    void agentStore.load().catch(() => {}); // the list loads with the route, below
    return () => {
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('dragover', keep);
      window.removeEventListener('drop', keep);
    };
  });

  // The conversation the hash points at, fresh each time you open it; a new chat starts empty, and so does the composer.
  // staff-engineer: a draft never follows you into another chat, where Enter would send it to another agent; a draft
  // per chat is the way to keep them, if that's wanted.
  $effect(() => {
    const r = route;
    problem = '';
    confirming = false;
    renaming = null;
    text = '';
    files = carried && r.view === 'open' && r.id === carried.id ? carried.files : []; // the new chat's, else none
    carried = null;
    notes = [];
    items = [];
    finding = null;
    // Untracked: a request reads the connection's state, which must not make this run again.
    untrack(() => {
      void loadList(); // its turns' states move on while you're elsewhere
      if (r.view === 'open') {
        if (thread?.id !== r.id) thread = null;
        void loadThread(r.id, false, r.at);
      } else {
        thread = null;
      }
    });
    // Not on a phone opening a chat: its keyboard would cover the conversation.
    if (r.view === 'new' || (r.view === 'open' && untrack(() => roomy.current))) void tick().then(() => box?.focus());
  });

  $effect(() => {
    if (route.view === 'list' && toList) {
      toList = false;
      void tick().then(() => chats?.focus());
    }
  });

  // While a turn is on its way, follow the chat's events stream; ask every few seconds when it isn't there or falls
  // silent (only while the page is in front). The stream ends once no turn is on its way; it also stops when you
  // leave the chat. The browser connects again by itself when the server closes it (every two minutes).
  $effect(() => {
    const id = following;
    if (!id) return;
    const stream = typeof EventSource === 'undefined' ? null : new EventSource(`/ui/api/chat/conversations/${id}/events`);
    let heard = Date.now() - STALE_GRACE_MS; // a few seconds to connect before asking
    const settled = () => (thread && !open(thread.messages) ? loadList() : undefined);
    stream?.addEventListener('message', (e) => {
      heard = Date.now();
      seq++; // newer than any answer still on its way
      if (showing(id)) void show(id, JSON.parse(e.data) as Thread).then(settled);
    });
    stream?.addEventListener('ping', () => (heard = Date.now()));
    stream?.addEventListener('end', () => stream.close());
    const timer = setInterval(() => {
      if (document.visibilityState !== 'visible' || !needsPoll(stream?.readyState ?? null, heard, Date.now())) return;
      void loadThread(id, true).then(settled);
    }, POLL_MS);
    return () => {
      clearInterval(timer);
      stream?.close();
    };
  });

  // The links under the replies: asked for when you open a chat and when a turn finishes having changed something, not
  // at each change of the conversation. An answer for a chat you've left is dropped.
  $effect(() => {
    const key = askChanges;
    const id = untrack(() => thread?.id);
    if (!key || !id) return;
    let stale = false;
    void api.get<{ changes: Record<string, Change[]> }>(`/chat/conversations/${id}/changes`)
      .then((got) => { if (!stale) changes = got.changes; })
      .catch(() => {}); // the replies stand without their links
    return () => { stale = true; };
  });

  // A phone's keyboard covers the page without resizing it: the visual viewport is what it leaves. The chat stops above
  // it, so the composer and the end of the conversation stay in view, and the @ finder's sheet with them. Only while you
  // type: a pinch, or the address bar coming and going, leaves the chat alone.
  $effect(() => {
    const vv = window.visualViewport;
    if (!vv || !root) return;
    const fit = () => {
      if (!root) return;
      const field = document.activeElement;  // the composer, or the @ finder's field
      const typing = (field === box || (!!field && root.contains(field) && field.matches('[role=dialog] input'))) && vv.scale === 1;
      const covered = typing ? Math.max(0, root.getBoundingClientRect().bottom - vv.offsetTop - vv.height) : 0;
      const stick = !!scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
      root.style.setProperty('--keyboard', `${covered}px`);
      if (stick) void toBottom();
    };
    vv.addEventListener('resize', fit);
    vv.addEventListener('scroll', fit);
    return () => {
      vv.removeEventListener('resize', fit);
      vv.removeEventListener('scroll', fit);
    };
  });

  async function send() {
    if (busy || !text.trim() || (route.view === 'open' && !thread)) return;
    problem = '';
    busy = true;
    try {
      // A new chat, or a message that starts with @: to the agent it names, or nowhere; never to the chat's own by mistake.
      const to = route.view === 'new' || handsOff(text) ? addressee(text, agentStore.list) : null;
      if (to && 'error' in to) {
        problem = to.error;
        return;
      }
      // The files sent: one added while they upload stays for the next message.
      const sending = files, adding = notes, others = items;
      const unsent = () => files.filter((f) => !sending.includes(f));
      if (route.view === 'new') {
        const fields = { agent_id: to!.agent.id, text: to!.text, ...(route.group ? { group_id: route.group } : {}) }; // in that group
        const made = await api.post<Thread>('/chat/conversations', messageBody(fields, sending, adding, others));
        seq++;
        thread = made;
        text = '';
        carried = { id: made.id, files: unsent() }; // the route's effect, as the hash changes, gives them back
        location.hash = `#/chat/${made.id}`;
      } else if (thread) {
        const id = thread.id;
        const sent = await api.post<Thread>(`/chat/conversations/${id}/messages`,
          messageBody(to ? { agent_id: to.agent.id, text: to.text } : { text: text.trim() }, sending, adding, others));
        if (!showing(id)) return void loadList(); // you've opened another chat meanwhile: it stays, its draft too
        seq++;
        thread = sent;
        text = '';
        files = unsent();
        notes = notes.filter((n) => !adding.includes(n));
        items = items.filter((i) => !others.includes(i));
        await toBottom();
      }
      void loadList();
    } catch (err) {
      if (err instanceof HttpError) problem = err.message;
      else fail(err, 'Couldn’t send that');
    } finally {
      busy = false;
    }
  }

  async function retry() {
    if (!failed || busy) return;
    busy = true;
    try {
      const id = thread!.id;
      const again = await api.post<Thread>(`/chat/messages/${failed.id}/retry`);
      if (!showing(id)) return void loadList();
      seq++;
      thread = again;
      void loadList();
    } catch (err) {
      fail(err, 'Couldn’t try again');
    } finally {
      busy = false;
    }
  }

  async function stop(m: Message) {
    if (!thread || busy) return;
    busy = true;
    try {
      const id = thread.id;
      const stopped = await api.post<Thread>(`/chat/messages/${m.id}/stop`);
      if (!showing(id)) return void loadList();
      seq++;
      thread = stopped;
      void loadList();
    } catch (err) {
      fail(err, 'Couldn’t stop it');
      if (thread) void loadThread(thread.id, true); // it may have ended meanwhile
    } finally {
      busy = false;
    }
  }

  async function rename(e: SubmitEvent) {
    e.preventDefault();
    const title = renaming?.trim();
    if (!thread || !title) return;
    const id = thread.id;
    try {
      const renamed = await api.patch<Thread>(`/chat/conversations/${id}`, { title });
      if (!showing(id)) return void loadList();
      seq++;
      thread = renamed;
      stopRenaming();
      void loadList();
    } catch (err) {
      fail(err, 'Couldn’t rename this chat');
    }
  }

  async function remove() {
    confirming = false;
    if (!thread) return;
    const { id, title } = thread;
    try {
      await api.del(`/chat/conversations/${id}`);
      list = (list ?? []).filter((c) => c.id !== id);
      toList = true;
      location.hash = '#/chat';
      toast(`Deleted “${title}”`);
    } catch (err) {
      fail(err, 'Couldn’t delete this chat');
    }
  }

  /** Archive or unarchive the open chat, with Undo, as the list's rows do (archiveChats). Only its mark changes:
   *  a turn on its way answers into the archive, which the toast says. */
  async function setArchived(archived: boolean) {
    if (!thread || busy) return;
    const t = thread;
    busy = true;
    try {
      await archiveChats([{ ...t, turn: open(t.messages) ? 'working' : null }], archived, () => changed([t.id]));
    } finally {
      busy = false;
    }
  }

  /** These chats changed, from the list or the header: the list again, and the open chat's, or the list in its place
   *  once it's deleted. */
  async function changed(ids: string[], deleted = false) {
    const id = thread?.id;
    if (id && ids.includes(id)) {
      if (deleted) {
        thread = null;
        location.hash = '#/chat';
      } else if (showing(id)) void loadThread(id, true);
    }
    await loadList();
  }

  function startRenaming() {
    renaming = thread!.title;
    void tick().then(() => titleBox?.select());
  }
  function stopRenaming() {
    renaming = null;
    void tick().then(() => renameButton?.focus());
  }

  /** Back to your message from the finder, the caret where it wrote. */
  function resume(caret: number) {
    finding = null;
    void tick().then(() => {
      box?.focus();
      box?.setSelectionRange(caret, caret);
    });
  }

  /** What the finder picked: a note or another item goes with the message, its title where the @ was (⇧↵:
   *  the finder stays for the next); an agent addresses the message, as completing @name did. */
  function found(o: Option, keep: boolean) {
    if (!finding) return;
    if (o.kind === 'agent') {
      const put = putAgent(text, finding, o.agent.name);
      text = put.text;
      return resume(put.caret);
    }
    let title: string;
    if (o.kind === 'note') {
      title = o.note.title;
      if (!notes.some((n) => noteKey(n) === noteKey(o.note))) notes = [...notes, { vault_id: o.note.vault_id, path: o.note.path, title }];
    } else {
      title = itemTitle(o.item);
      const item: AddedItem = { kind: o.item.kind, ref: o.item.id, title };
      if (!items.some((i) => itemKey(i) === itemKey(item))) items = [...items, item];
    }
    const put = putNote(text, finding, title);
    text = put.text;
    finding = put.spot;
    if (!keep) {
      const done = closed(text, finding, '');
      text = done.text;
      resume(done.caret);
    }
  }

  /** A task's chip opens it on the board, as a search hit does: its JSON first. */
  async function openTask(ref: string) {
    try {
      openFound({ goal: await api.get<Goal>(`/goals/${encodeURIComponent(ref)}`) });
    } catch (err) {
      fail(err, 'That task is gone');
    }
  }
  const ICONS: Record<ItemKind, IconName> = { goal: 'subgoal', contact: 'contacts', article: 'reader', highlight: 'highlights' };

  /** The finder closed with nothing more picked: what you typed in it stays in your message, which Enter sends. */
  function unfound(query: string, andSend: boolean) {
    if (!finding) return;
    const done = closed(text, finding, query);
    text = done.text;
    resume(done.caret);
    if (andSend) void send();
  }

  function keydown(e: KeyboardEvent) {
    if (e.isComposing || e.keyCode === 229) return; // an input method's keys (229: Safari's Enter that ends one)
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void send();
    }
  }

  /** An @ typed at the start of a word opens the finder. */
  function typed(e: Event) {
    const t = e.currentTarget as HTMLTextAreaElement;
    const at = opens(t.value, t.selectionStart ?? 0, (e as InputEvent).inputType?.startsWith('insert') ?? true);
    if (at !== null && route.view !== 'list') finding = spotAt(at);
  }

  function attach(list: FileList | null | undefined) {
    const added = addFiles(files, Array.from(list ?? []));
    files = added.files;
    for (const why of added.refused) toast(why, { tone: 'error' });
    if (picker) picker.value = '';
  }
  const withFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files');
  const time = (iso: string) => stamp(iso, board.tz, board.now);

  // The list's meta line and its strip's count (docs/UI.md rule 10): how many chats, and how many of them have a turn
  // still waiting for its run to start (turn 'waiting', the rows' "· waiting"; one already working isn't counted).
  const waiting = $derived((list ?? []).filter((c) => c.turn === 'waiting').length);
  const said = $derived(list ? `${list.length} ${list.length === 1 ? 'chat' : 'chats'}` : '');
  const picked = $derived(route.view === 'list' ? null : route.view === 'new' ? 'new' : route.id);
  // A new chat's group, by name once the list has it; one that's gone is said when you send (404).
  const inGroup = $derived(route.view === 'new' && route.group ? (groups.find((g) => g.id === route.group) ?? null) : null);
  const newChat = () => (location.hash = '#/chat/new');
</script>

{#snippet filesOf(m: Message, label: string)}
  {#if m.files?.length}
    <ul class="sent" class:theirs={m.author_id !== 0} aria-label={label}>
      {#each m.files as f (f.id)}
        <li><a href="/ui/api/chat/files/{f.id}" download={f.name} title="Download {f.name}">{f.name}</a> <span class="muted">{fileSize(f.size)}</span></li>
      {/each}
    </ul>
  {/if}
{/snippet}

{#snippet after(m: Message)}
  {#if m.changes && changes[m.id]?.length}
    <ul class="changes" aria-label="What @{m.author} changed">
      {#each changes[m.id] as c (`${c.kind} ${c.id}`)}
        <li>
          <span class="muted">{changeLabel(c)}</span>
          {#if c.link}<a href={c.link}>{c.title}</a>{:else}<button type="button" class="found" onclick={() => openFound(c)}>{c.title}</button>{/if}
        </li>
      {/each}
    </ul>
  {/if}
  <p class="details muted"><time datetime={m.created_at}>{time(m.created_at)}</time>{#each replyDetails(m) as d}<span> · {d}</span>{/each}</p>
{/snippet}

<div class="chat" bind:this={root}>
<ListPane title="Chat" current={picked} count={list?.length} countLabel={said}>
  {#snippet meta()}{said}{#if waiting} · <span class="live">{waiting} waiting</span>{/if}{/snippet}
  {#snippet column()}
    <ChatList {list} {groups} archived={archivedCount} current={route.view === 'open' ? route.id : null} bind:nav={chats} bind:selected onchanged={changed} />
  {/snippet}
  {#snippet detail()}
    {#if route.view !== 'list'}
      <section class="talk" class:dragging aria-label={route.view === 'new' ? 'New chat' : (thread?.title ?? 'Chat')}
        ondragover={(e) => { if (withFiles(e)) { e.preventDefault(); dragging = true; } }}
        ondragleave={(e) => { if (!(e.currentTarget as Node).contains(e.relatedTarget as Node | null)) dragging = false; }}
        ondrop={(e) => { if (withFiles(e)) { e.preventDefault(); dragging = false; attach(e.dataTransfer?.files); } }}>
        <header class="head">
          {#if route.view === 'new'}
            <h2>New chat</h2>
            {#if inGroup}<span class="with muted">in {inGroup.name}</span>{/if}
          {:else if thread}
            {#if renaming !== null}
              <form class="rename" onsubmit={rename}>
                <input class="input" bind:this={titleBox} bind:value={renaming} maxlength="80" aria-label="Chat title"
                       onkeydown={(e) => e.key === 'Escape' && stopRenaming()} />
                <button class="btn" type="submit">Save</button>
                <button class="btn quiet" type="button" onclick={stopRenaming}>Cancel</button>
              </form>
            {:else}
              <h2>{thread.title}</h2>
              <span class="with muted">with @{thread.agent}{#if levelWords(thread, who)}{' · '}<span title={[held !== 'standard' && `This chat holds ${held} data${because}: only agents cleared for it can answer here, and they send only to you.`,
                pending && `${who ?? 'An agent'} is cleared for ${pending} and is still answering: until that reply ends, only agents cleared for ${pending} can be addressed here.`].filter(Boolean).join(' ')}>{levelWords(thread, who)}</span>{/if}</span>
              <span class="actions">
                <!-- One button that turns into the other, so the focus stays on it. -->
                <button class="icon" aria-label={thread.archived_at ? 'Unarchive chat' : 'Archive chat'}
                        title={thread.archived_at ? 'Unarchive: back to the list' : 'Archive: out of the list, kept whole'}
                        onclick={() => setArchived(!thread?.archived_at)}><Icon name={thread.archived_at ? 'unarchive' : 'archive'} size={16} /></button>
                <button class="icon" bind:this={renameButton} aria-label="Rename chat" title="Rename chat" onclick={startRenaming}><Icon name="pen" size={16} /></button>
                <button class="icon danger" aria-label="Delete chat" title="Delete chat" onclick={() => (confirming = true)}><Icon name="trash" size={16} /></button>
              </span>
            {/if}
          {/if}
        </header>
        {#if thread}
          <ConfirmDialog open={confirming} question="Delete “{thread.title}” for good, with all its messages and files?"
            detail="Its runs stay in the agent’s run log." action="Delete chat" onconfirm={remove} oncancel={() => (confirming = false)} />
        {/if}

        {#if thread?.anchor}
          {@const a = thread.anchor}
          {@const name = a.path.split('/').pop()?.replace(/\.md$/, '')}
          {#if a.from === null}
            <p class="about muted">About the whole note <a href={passageHref(a.vault_id, a.path, thread.id)}>{name}</a></p>
          {:else}
            <p class="about muted">About a passage of <a href={passageHref(a.vault_id, a.path, thread.id)}>{name}</a>: “{(a.passage ?? '').length > 120 ? `${a.passage?.slice(0, 119)}…` : a.passage}”</p>
          {/if}
        {/if}
        <div class="scroll" bind:this={scroller} tabindex="-1">
          {#if route.view === 'new'}
            <p class="hint muted">Write @ and the name of the agent you want to talk to, then your message. It answers with its own model and its usual access; each message you send is one of its runs.</p>
          {:else if !thread}
            <p class="hint muted">Loading…</p>
          {:else}
            <ol class="messages" aria-live="polite">
              {#each thread.messages as m (m.id)}
                {#if m.author_id === 0}
                  <li id="m-{m.id}" class="mine" class:flash={flashed === m.id}>
                    <div class="bubble">{m.text}</div>
                    {#if m.notes?.length}
                      <ul class="sent chips" aria-label="Notes">
                        {#each m.notes as n (n.id)}
                          <li><a class="chip" class:moved={n.moved || n.hidden} href={noteHref(n.vault_id, n.path)}
                                 title={n.moved ? `${n.path}: moved, renamed or deleted since; no agent gets this copy any more`
                                   : n.hidden ? `${n.path}: in a folder hidden from agents since; no agent gets this copy any more` : n.path}><Icon name="notes" size={13} />{n.title}</a></li>
                        {/each}
                      </ul>
                    {/if}
                    {#if m.items?.length}
                      <ul class="sent chips" aria-label="Context">
                        {#each m.items as i (i.id)}
                          {@const why = i.gone ? `${i.title}: deleted since; no agent gets this copy any more` : i.title}
                          <li>{#if i.gone}<span class="chip moved" title={why}><Icon name={ICONS[i.kind]} size={13} />{i.title}</span>
                            {:else if i.link}<a class="chip" href={i.link} title={why}><Icon name={ICONS[i.kind]} size={13} />{i.title}</a>
                            {:else}<button type="button" class="chip" title={why} onclick={() => openTask(i.ref)}><Icon name={ICONS[i.kind]} size={13} />{i.title}</button>{/if}</li>
                        {/each}
                      </ul>
                    {/if}
                    {@render filesOf(m, 'Files')}
                    <time class="muted" datetime={m.created_at}>{time(m.created_at)}</time>
                  </li>
                {:else}
                  <li id="m-{m.id}" class="reply" class:flash={flashed === m.id} aria-busy={m.state !== 'done' && m.state !== 'failed'}>
                    <span class="who">@{m.author}</span>
                    {#if m.state === 'done'}
                      <div class="md">{@html md(m.id, m.text)}</div>
                      {#if m.proposal && thread.anchor}
                        <p class="proposed muted">{m.proposal.applied ? 'Its change to the passage is in the note.' : 'It proposed a change to the passage:'}
                          <a href={passageHref(thread.anchor.vault_id, thread.anchor.path, thread.id)}>Open the note</a></p>
                      {/if}
                      {@render filesOf(m, `Files from @${m.author}`)}
                      {@render after(m)}
                    {:else if m.state === 'failed'}
                      {#if m.partial}<div class="md partial">{@html draft(m.id, m.partial)}</div>{/if}
                      <p class="failed"><strong>Failed:</strong> {m.error}</p>
                      {@render filesOf(m, `Files from @${m.author}`)}
                      {@render after(m)}
                      {#if failed?.id === m.id}<button class="btn" onclick={retry} disabled={busy}><Icon name="repeat" size={15} />Retry</button>{/if}
                    {:else}
                      {#if m.partial}<div class="md">{@html draft(m.id, m.partial)}</div>{/if}
                      {@render filesOf(m, `Files from @${m.author}`)}
                      <div class="pending muted">
                        <span class="dots" aria-hidden="true"></span>{turnLabel(m)}
                        {#if onItsWay(m)}<button class="btn quiet stop" onclick={() => stop(m)} disabled={busy}>Stop</button>{/if}
                      </div>
                    {/if}
                  </li>
                {/if}
              {/each}
            </ol>
          {/if}
        </div>

        {#if finding}
          <NoteFinder agents={agentStore.list} addresses={addressing(text, finding.at)} {chosen} added={notes} addedItems={items} onpick={found} onclose={unfound} />
        {/if}
        <form class="composer" bind:offsetHeight={composerH} onsubmit={(e) => { e.preventDefault(); void send(); }}>
          {#if pending}<p class="restricted muted">Until {who ? `${who} answers` : 'the reply on its way ends'}, only agents cleared for {pending} can be addressed here. To talk to another, wait, stop that reply, or start a <a href="#/chat/new">new chat</a>.</p>
          {:else if thread?.restricted}<p class="restricted muted">Only agents cleared for {held} can be addressed here: this chat has {held} data in it{because}. To talk to another, start a <a href="#/chat/new">new chat</a>.</p>{/if}
          {#if thread?.archived_at}<p class="archived muted">Archived. Sending a message brings it back to the list.
            <button type="button" class="btn quiet" onclick={() => void setArchived(false).then(() => box?.focus())}>Unarchive</button></p>{/if}
          {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
          {#if notes.length}
            <ul class="attached" aria-label="Notes to send">
              {#each notes as n, i (noteKey(n))}
                <li><Icon name="notes" size={13} /><span class="name">{n.title}</span>
                  <button type="button" class="tool" aria-label="Remove {n.title}" onclick={() => (notes = notes.filter((_, j) => j !== i))}><Icon name="close" size={13} /></button></li>
              {/each}
            </ul>
          {/if}
          {#if items.length}
            <ul class="attached" aria-label="Context to send">
              {#each items as it, i (itemKey(it))}
                <li><Icon name={ICONS[it.kind]} size={13} /><span class="name">{it.title}</span>
                  <button type="button" class="tool" aria-label="Remove {it.title}" onclick={() => (items = items.filter((_, j) => j !== i))}><Icon name="close" size={13} /></button></li>
              {/each}
            </ul>
          {/if}
          {#if files.length}
            <ul class="attached" aria-label="Files to send">
              {#each files as f, i (`${f.name} ${f.size} ${f.lastModified}`)}
                <li><span class="name">{f.name}</span> <span class="muted">{fileSize(f.size)}</span>
                  <button type="button" class="tool" aria-label="Remove {f.name}" onclick={() => (files = files.filter((_, j) => j !== i))}><Icon name="close" size={13} /></button></li>
              {/each}
            </ul>
          {/if}
          <input type="file" multiple hidden bind:this={picker} aria-label="Files to attach" onchange={() => attach(picker?.files)} />
          <button class="btn quiet attach" type="button" aria-label="Attach files" title="Attach files, or drop them on the chat · up to 25 MB each"
                  onclick={() => picker?.click()}><Icon name="attach" size={17} /></button>
          <textarea bind:this={box} bind:value={text} rows="2" maxlength="20000" aria-label="Message" aria-haspopup="dialog"
                    placeholder={route.view === 'new' ? '@assistant What’s on this week?' : phone.current ? `Message @${thread?.agent ?? ''}` : `Message @${thread?.agent ?? ''}; @ adds a note, task or contact, or @name to hand off`}
                    onkeydown={keydown} oninput={typed}></textarea>
          <button class="btn primary" type="submit" disabled={busy || !text.trim() || (route.view === 'open' && !thread)}>Send</button>
        </form>
      </section>
    {:else}
      <section class="talk empty"><p class="muted">Pick a chat, or start a <a href="#/chat/new">new one</a>.</p></section>
    {/if}
  {/snippet}
</ListPane>
</div>
{#if !finding && !selected}<ActionOverlay label="Quick actions" create={{ label: 'New chat', onclick: newChat }} lift={route.view === 'list' ? 0 : composerH} />{/if}

<style>
  /* The frame is ListPane's (docs/UI.md rules 8, 9): the list's column, its fold into a strip, its title. A phone's
     keyboard lifts the whole page (--keyboard, above). */
  .chat { flex: 1; min-height: 0; display: flex; flex-direction: column; padding-bottom: var(--keyboard, 0px); box-sizing: border-box; }
  .chat > :global(*) { flex: 1; min-height: 0; }
  ul { list-style: none; margin: 0; padding: 0; }
  .live { color: var(--accent); }
  .failed strong { color: var(--danger); }

  /* The conversation on the paper (rule 22), in one column: its title, the messages and the composer each at most
     760 px, centred. */
  .talk { position: relative; min-height: 0; min-width: 0; display: flex; flex-direction: column; background: var(--paper); container: talk / inline-size; }
  .talk.empty { display: grid; place-items: center; }
  .head, .composer { width: 100%; max-width: 760px; margin-inline: auto; box-sizing: border-box; }
  .head { flex: none; display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) 10px; padding: 22px var(--s5) var(--s3); }
  h2 { min-width: 0; margin: 0; font-size: var(--fs-lg); font-weight: var(--title-weight); overflow-wrap: anywhere; }
  .with { font-size: var(--fs-sm); }
  .actions { margin-left: auto; display: flex; gap: 2px; align-self: center; }
  .icon { width: 30px; height: 30px; display: grid; place-items: center; padding: 0; border: 0; border-radius: var(--radius); background: none; color: var(--ink-3); }
  .icon:hover { background: var(--hover); color: var(--ink); }
  .icon.danger:hover { color: var(--danger); }
  .rename { flex: 1; display: flex; gap: var(--s2); }
  .rename .input { flex: 1; min-width: 0; }

  .scroll { flex: 1; min-height: 0; overflow: auto; padding: var(--s2) var(--s5) var(--s5); }
  .scroll:focus { outline: none; } /* ListPane's fold gives it the focus, so End and Space page it */
  .hint { max-width: 560px; margin: var(--s5) auto; text-align: center; }
  .messages { list-style: none; margin: 0 auto; padding: 0; max-width: calc(760px - 2 * var(--s5)); display: flex; flex-direction: column; gap: var(--s4); }
  .mine { align-self: flex-end; max-width: 85%; display: flex; flex-direction: column; align-items: flex-end; gap: 2px; }
  .bubble { padding: var(--s2) var(--s3); border-radius: 12px 12px 4px 12px; background: var(--accent-soft); white-space: pre-wrap; overflow-wrap: anywhere; }
  .reply { display: flex; flex-direction: column; align-items: flex-start; gap: var(--s1); max-width: 100%; }
  .who { font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .messages .flash { border-radius: var(--radius); animation: flash 1.6s var(--ease); }
  @keyframes flash { 0%, 40% { background: var(--accent-soft); box-shadow: 0 0 0 2px var(--accent); } }
  .md { max-width: 100%; overflow-wrap: anywhere; line-height: 1.55; }
  .md :global(p) { margin: 0 0 0.6em; }
  .md :global(p:last-child) { margin-bottom: 0; }
  .md :global(pre) { overflow: auto; padding: var(--s3); border-radius: var(--radius); background: var(--hover); }
  .md :global(table) { display: block; overflow-x: auto; border-collapse: collapse; }
  .md :global(td), .md :global(th) { border: 1px solid var(--line); padding: 4px 8px; }
  .details { margin: 0; font-size: var(--fs-xs); overflow-wrap: anywhere; }
  time { font-size: var(--fs-xs); }
  .changes { display: flex; flex-direction: column; gap: 2px; font-size: var(--fs-sm); max-width: 100%; }
  .changes li { overflow-wrap: anywhere; }
  .found { padding: 0; border: 0; background: none; color: var(--accent); font: inherit; text-align: left; cursor: pointer; text-decoration: underline; overflow-wrap: anywhere; }
  .failed { margin: 0; }
  .pending { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .stop { padding-block: 2px; font-size: var(--fs-sm); }
  .partial { opacity: 0.75; }
  .dots { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); animation: pulse 1.2s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: 0.25; } }
  @media (prefers-reduced-motion: reduce) { .dots { animation: none; } }

  .talk.dragging { outline: 2px dashed var(--accent); outline-offset: -4px; }
  .sent { display: flex; flex-direction: column; align-items: flex-end; gap: 2px; font-size: var(--fs-sm); max-width: 100%; }
  .sent.theirs { align-items: flex-start; }  /* a reply's files, under it on the left */
  .sent li, .attached li { overflow-wrap: anywhere; }
  .attached { flex-basis: 100%; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s2); font-size: var(--fs-sm); }
  .attached li { display: inline-flex; align-items: center; gap: var(--s1); max-width: 100%; padding: 2px var(--s1) 2px var(--s2);
                 border: 1px solid var(--line); border-radius: var(--radius); }
  .attached .name { min-width: 0; }
  .tool { flex: none; display: inline-grid; place-items: center; border: 0; background: none; color: var(--ink-3); padding: 2px; border-radius: 4px; cursor: pointer; }
  .tool:hover { background: var(--hover); color: var(--ink); }
  /* The composer's controls one height (rule: Chat), so a one-line message, the Attach button and Send are centred on
     one line; a longer message grows upward, its buttons staying at its foot. */
  .attach { flex: none; width: 40px; height: 40px; justify-content: center; padding: 0; }
  .composer { flex: none; position: relative; display: flex; flex-wrap: wrap; align-items: flex-end; gap: var(--s2); padding: 10px var(--s5) 20px; }
  .composer .primary { height: 40px; }
  .composer textarea { flex: 1; min-width: 0; resize: none; max-height: 40vh; field-sizing: content; min-height: 40px; box-sizing: border-box;
                       padding: 9px var(--s3); border: 1px solid var(--line-strong); border-radius: 10px; background: var(--surface); color: inherit; font: inherit; }
  /* Below 844 px the conversation reaches the window's corner, where the lifted + sits: its end scrolls clear of it. */
  @container talk (width < 844px) { .scroll { padding-bottom: calc(var(--s4) + 34px + var(--s3)); } }
  @container talk (width < 520px) { .head, .scroll, .composer { padding-inline: var(--s3); } }
  .problem { flex-basis: 100%; margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .restricted { flex-basis: 100%; margin: 0; font-size: var(--fs-sm); }
  .archived { flex-basis: 100%; margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); font-size: var(--fs-sm); }
  .chips { flex-direction: row; flex-wrap: wrap; justify-content: flex-end; gap: var(--s1); }
  .chip { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; padding: 1px 8px; border-radius: 999px; background: var(--accent-soft);
          color: var(--accent); font-weight: 500; text-decoration: none; overflow-wrap: anywhere; }
  .chip:hover { text-decoration: underline; }
  .chip.moved { background: var(--hover); color: var(--ink-3); }
  .about { flex: none; width: 100%; max-width: 760px; margin: 0 auto; box-sizing: border-box; padding: 0 var(--s5) var(--s2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .proposed { margin: 0; font-size: var(--fs-sm); }
</style>
