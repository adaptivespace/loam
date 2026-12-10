<script lang="ts">
  // The Reader's Sources: its second tab, beside Unread. Every way into the Reader is added and managed here,
  // the same way: three add buttons of one shape (Save a page, Follow a feed, Get a newsletter), each opening one small
  // form in the pane, and one list in sections (newsletters by sender, feeds, the pages you save). A source opens in the
  // pane where an article would: what it is, its actions, and what it brought in, each opening in the Reader.
  // - A feed: Rename, Pause or Resume, Unfollow; its documents stay.
  // - A newsletter: Rename, and Unsubscribe by what its mails say (loam.reader_newsletters): loam does One-Click
  //   itself; a link or a mail is yours to open, and then you say it's done. Its issues stay.
  // - The pages you save: the bookmarklet, and the latest you saved.
  // A document opened from a pane has that pane as its way back, where its row then has the focus.
  // Its addresses are lib/readersources' (the bookmarklet's #/reader/save lands on Save a page, filled in). The mailbox's
  // login stays in the Reader’s settings.
  import { onMount, tick, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { ago, dateIn, dayLabel } from '../lib/format';
  import { fromPane, readerHref } from '../lib/highlights';
  import { takeRow } from '../lib/highlights.svelte';
  import { bookmarklet, feedStatus, savedError, savedNote, type Choice, type Feed, type OpmlResult, type Saved } from '../lib/readerfeeds';
  import { readerFeeds } from '../lib/readerfeeds.svelte';
  import type { Inbox } from '../lib/readerinbox';
  import {
    ADD_CHOICES, addHref, feedHref, feedMeta, mailboxAddress, newsletterHref, newsletterMeta, openable, PAGES_HREF, paneHref, SOURCES, sourcesRoute, unsubscribedNote, wayOutHint,
    type AddKind, type Newsletter, type NewsletterDetail, type Unsubscribed,
  } from '../lib/readersources';
  import { unreadSaid, type Doc } from '../lib/reading';
  import { reading } from '../lib/reading.svelte';
  import { toast } from '../lib/toasts.svelte';
  import AddChoices from './AddChoices.svelte';
  import DocItem from './DocItem.svelte';
  import ListPane from './ListPane.svelte';
  import ListTabs from './ListTabs.svelte';
  import SourceList, { type SourceSection } from './SourceList.svelte';
  import SourcePane from './SourcePane.svelte';

  let { hash }: { hash: string } = $props();
  const route = $derived(sourcesRoute(hash) ?? { pane: null, add: null, url: null });
  const pane = $derived(route.pane);
  const shown = $derived(route.add ? null : pane); // the source in the pane: none while a form has it
  const unread = $derived(unreadSaid(reading.listing ? reading.docs : null, reading.more)); // the list's meta line (docs/UI.md, Reader)

  const feeds = $derived(readerFeeds.list); // the Reader's, watched for a first fetch landing (lib/readerfeeds.svelte)
  let newsletters = $state<Newsletter[]>([]);
  let inbox = $state<Inbox | null>(null);
  let pages = $state<number | null>(null);
  let loaded = $state(false);
  let busy = $state('');

  const fail = (err: unknown, fallback = 'Something went wrong') => toast(err instanceof HttpError ? err.message : fallback, { tone: 'error' });
  const loadFeeds = () => readerFeeds.load();
  const loadNewsletters = async () => (newsletters = (await api.get<{ newsletters: Newsletter[] }>('/reading/newsletters')).newsletters);
  const loadPages = async () => (pages = (await api.get<{ total: number }>('/reading/documents?saved=true&anywhere=true&limit=1')).total);
  async function loadAll() {
    await Promise.all([loadFeeds(), loadNewsletters(), loadPages(), api.get<{ inbox: Inbox | null }>('/reading/inbox').then((r) => (inbox = r.inbox))]);
  }
  onMount(() => void loadAll().catch((err) => fail(err, 'Couldn’t load your sources')).finally(() => (loaded = true)));

  async function act(what: string, fn: () => Promise<void>) {
    if (busy) return;
    busy = what;
    try {
      await fn();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  const address = $derived(mailboxAddress(inbox?.config.user));

  // --- Adding ------------------------------------------------------------------------------------------------------------
  /** The add form open, in the address (?add=), replacing it rather than adding a step to Back: a reload keeps the form,
   *  and the bookmarklet can open it. It takes the pane, the source there kept under it (hidden) for when it closes. */
  function pickAdd(kind: AddKind | null) {
    location.replace(kind ? addHref(kind, null, pane) : pane ? paneHref(pane) : SOURCES);
  }
  let pageUrl = $state('');
  let feedUrl = $state('');
  let choices = $state<Choice[]>([]);
  let field: HTMLInputElement | undefined = $state();
  let opml: HTMLInputElement | undefined = $state();
  let addPane: HTMLElement | undefined = $state();
  // Arriving with ?url= (the bookmarklet, Android's Share): the page's address filled in, for you to Save; never saved
  // by the link alone (ADR 0028). A form opened puts the focus in its field, or on its heading when it has none (no
  // mailbox), so Esc reaches it; closed (Cancel, Esc, a feed followed), the focus goes back where it was when it opened
  // (an add button, the +, the saved pages' Save a page), else to its add button (arriving by the address); when that's
  // hidden (on a phone, the list folded), to the heading of the pane showing.
  let opener: HTMLElement | null = null;
  let sourcePane: HTMLElement | undefined = $state();
  $effect(() => {
    const [add, url] = [route.add, route.url];
    untrack(() => {
      if (add === 'page' && url) pageUrl = url;
      if (add) {
        const at = document.activeElement;
        if (!addPane?.contains(at)) opener = at instanceof HTMLElement && at !== document.body ? at : document.querySelector<HTMLElement>('[aria-controls="add-form"]');
        void tick().then(() => (field ?? addPane?.querySelector<HTMLElement>('h1'))?.focus());
      } else if (opener) {
        const to = opener;
        opener = null;
        // Only when the focus went with the form: not from a row followed in the list meanwhile, which keeps it.
        if (!document.activeElement || document.activeElement === document.body) void tick().then(() => {
          if (to.isConnected && to.checkVisibility()) to.focus();
          else sourcePane?.querySelector<HTMLElement>('h1')?.focus();
        });
      }
    });
  });
  function onAddKey(e: KeyboardEvent) {
    if (e.key !== 'Escape' || e.isComposing) return;
    e.preventDefault();
    e.stopPropagation();
    pickAdd(null);
  }

  const savePage = () => act('page', async () => {
    const done = await api.post<Saved>('/reading/save', { url: pageUrl.trim() }).catch((err) => {
      toast(savedError(err), { tone: 'error' });
      return null;
    });
    if (!done) return;
    toast(savedNote(done.saved, done.readable));
    pageUrl = '';
    void loadPages();
    void reading.load();
    location.hash = `#/reader/${done.document.id}`;
  });
  const follow = (url: string) => act('feed', async () => {
    const got = await api.post<Feed | { choose: Choice[] }>('/reading/feeds', { url: url.trim() });
    if ('choose' in got) {
      choices = got.choose;
      return;
    }
    choices = [];
    feedUrl = '';
    await loadFeeds();
    const added = feeds.find((f) => f.id === got.id) ?? got;
    toast(added.documents ? `Following ${added.name}: ${added.documents} in Unread` : `Following ${added.name}`);
    void reading.reload();
    location.hash = feedHref(added.id);
  });
  const importOpml = (file: File | undefined) => file && act('opml', async () => {
    const got = await api.post<OpmlResult>('/reading/feeds/opml', { opml: await file.text() });
    if (opml) opml.value = '';
    await loadFeeds();
    const parts = [`${got.added.length} added`, got.known.length && `${got.known.length} followed already`, got.refused.length && `${got.refused.length} not web addresses`];
    toast(`OPML: ${parts.filter(Boolean).join(', ')}`);
  });
  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast('Copied');
    } catch {
      toast('Couldn’t copy: select it and copy it yourself', { tone: 'error' });
    }
  }

  // --- The list ----------------------------------------------------------------------------------------------------------
  const sections = $derived<SourceSection[]>([
    { id: 'newsletters', title: 'Newsletters', empty: 'None yet: newsletters you get at the Reader’s address show here.',
      rows: newsletters.map((n) => ({ key: n.sender, href: newsletterHref(n.sender), name: n.name, meta: newsletterMeta(n),
        on: shown?.kind === 'newsletter' && shown.sender === n.sender, off: !!n.unsubscribed_at, dot: !n.unsubscribed_at && n.unread > 0 })) },
    { id: 'feeds', title: 'Feeds', empty: 'You don’t follow any feeds yet.',
      rows: [...feeds].sort((a, b) => a.name.localeCompare(b.name)).map((f) => ({ key: String(f.id), href: feedHref(f.id), name: f.name, meta: feedMeta(f),
        on: shown?.kind === 'feed' && shown.id === f.id, off: !f.enabled, bad: f.enabled && (f.health === 'failing' || f.health === 'needs_attention') })) },
    { id: 'pages', title: 'Pages you save', rows: [{ key: 'pages', href: PAGES_HREF, name: 'Saved pages', meta: pages === null ? '' : `${pages} saved`,
      on: shown?.kind === 'pages' }] },
  ]);

  // --- A source's pane ---------------------------------------------------------------------------------------------------
  const feed = $derived(pane?.kind === 'feed' ? feeds.find((f) => f.id === pane.id) ?? null : null);
  let newsletter = $state<NewsletterDetail | null>(null);
  let docs = $state<Doc[] | null>(null);
  let docsTotal = $state(0);
  let renaming = $state(false);
  let name = $state('');
  let asking = $state(false); // Unfollow asks first, in the row
  let opened = $state<{ how: 'link' | 'mailto' } | null>(null); // a link or mail you opened: did it work?
  // One-Click that didn't work: the sender's address to open instead, and why (never opened for you: a popup after an
  // await is blocked, so it's a link you click).
  let instead = $state<{ url: string; how: 'link' | 'mailto'; reason: string | null } | null>(null);
  // The feed's fetch its pane's documents were last asked for after: set as they're asked, so a request that fails isn't
  // made again (with its toast) at each of the watch's loads.
  let shownAt: string | null = null;
  let paneAsked = 0; // the newest request for the pane: an older answer arriving late is dropped, never shown
  const paneKey = $derived(pane ? JSON.stringify(pane) : '');
  $effect(() => {
    const key = paneKey;
    untrack(() => {
      renaming = asking = false;
      opened = instead = null;
      newsletter = null;
      docs = null;
      if (key) void loadPane();
    });
  });
  async function loadPane() {
    const p = pane;
    if (!p) return;
    const filter = p.kind === 'feed' ? `feed=${p.id}` : p.kind === 'newsletter' ? `sender=${encodeURIComponent(p.sender)}` : 'saved=true';
    shownAt = feed?.fetched_at ?? null;
    const n = ++paneAsked;
    try {
      const [got, detail] = await Promise.all([
        api.get<{ documents: Doc[]; total: number }>(`/reading/documents?${filter}&anywhere=true&limit=20`),
        p.kind === 'newsletter' ? api.get<NewsletterDetail>(`/reading/newsletters/${encodeURIComponent(p.sender)}`) : Promise.resolve(null),
      ]);
      if (n !== paneAsked || JSON.stringify(pane) !== JSON.stringify(p)) return; // asked again, or another source opened
      docs = got.documents;
      docsTotal = got.total;
      newsletter = detail;
    } catch (err) {
      if (n !== paneAsked) return;
      if (err instanceof HttpError && err.status === 404) location.replace(route.add ? addHref(route.add, route.url) : SOURCES); // an open form stays
      else fail(err, 'Couldn’t load this source');
    }
  }

  const patchFeed = (f: Feed, body: { name?: string; enabled?: boolean }) => act(`feed-${f.id}`, async () => {
    await api.patch<Feed>(`/reading/feeds/${f.id}`, body);
    renaming = false;
    await loadFeeds();
  });
  const unfollow = (f: Feed) => act(`unfollow-${f.id}`, async () => {
    await api.del(`/reading/feeds/${f.id}`);
    asking = false;
    await loadFeeds();
    toast(`Stopped following ${f.name}; its documents stay in the Reader`);
    location.hash = SOURCES;
  });
  const patchNewsletter = (n: Newsletter, body: { name?: string | null; unsubscribed?: boolean; how?: 'link' | 'mailto' }) => act(`news-${n.sender}`, async () => {
    newsletter = await api.patch<NewsletterDetail>(`/reading/newsletters/${encodeURIComponent(n.sender)}`, body);
    renaming = false;
    opened = null;
    await loadNewsletters();
    void reading.load(); // its issues' name in the Inbox
  });
  function rename(e: SubmitEvent) {
    e.preventDefault();
    const typed = name.trim();
    if (feed && typed && typed !== feed.name) void patchFeed(feed, { name: typed });
    else if (newsletter && typed !== newsletter.name) void patchNewsletter(newsletter, { name: typed || null });
    else renaming = false;
  }
  /** One-Click: loam posts it. A link or a mail is a real link in the pane, which you open yourself. */
  const oneClick = (n: Newsletter) => act(`leave-${n.sender}`, async () => {
    const got = await api.post<Unsubscribed>(`/reading/newsletters/${encodeURIComponent(n.sender)}/unsubscribe`);
    newsletter = got.newsletter;
    if (got.unsubscribed) {
      toast(`Unsubscribed from ${got.newsletter.name}`);
      await loadNewsletters();
      return;
    }
    instead = openable(got.open) ? { url: got.open, how: got.how, reason: got.reason } : null;
    if (!instead) toast(got.reason ?? 'One-Click didn’t work', { tone: 'error' });
  });
  // Back from the Reader (as Highlights' Documents): once the pane's documents are here, the row of what it
  // showed.
  let rows: HTMLElement | undefined = $state();
  $effect(() => takeRow(!!docs, () => rows));
  // The open feed fetched since its documents were loaded (its first fetch landing): they're loaded again.
  $effect(() => {
    if (feed && docs && feed.fetched_at !== shownAt) untrack(() => void loadPane());
  });
  // A feed that's gone (unfollowed elsewhere, a stale link): the list, as a newsletter that's gone does.
  $effect(() => {
    if (loaded && pane?.kind === 'feed' && !feeds.some((f) => f.id === pane.id)) untrack(() => location.replace(route.add ? addHref(route.add, route.url) : SOURCES));
  });
</script>

<!-- The Reader's frame (ListPane, docs/UI.md rules 6–10), its Sources tab in the list. -->
<ListPane title="Reader" current={route.add ? `add=${route.add}` : paneKey || null} count={unread?.n} countLabel={unread?.said}>
  {#snippet meta()}{unread?.said}{/snippet}
  {#snippet column()}
    <div class="tools">
      <ListTabs label="Reader" onpick={(id) => (location.hash = id === 'inbox' ? '#/reader' : SOURCES)} tabs={[
        { id: 'inbox', label: 'Unread', n: reading.listing?.counts.new, on: false },
        { id: 'sources', label: 'Sources', on: true },
      ]} />
    </div>

    <AddChoices open={route.add} onpick={(id) => pickAdd(id as AddKind | null)} controls="add-form" choices={ADD_CHOICES.map((c) => ({ id: c.kind, label: c.label, icon: c.icon }))} />

    {#if !loaded}
      <p class="muted">Loading…</p>
    {:else}
      <SourceList {sections}>
        {#snippet aside(s)}
          {#if s.id === 'newsletters' && address}to <span class="mono">{address}</span>
          {:else if s.id === 'feeds' && feeds.length}{feeds.length}{/if}
        {/snippet}
      </SourceList>
    {/if}
  {/snippet}

  {#snippet detail()}
  {#if route.add}
    {@const choice = ADD_CHOICES.find((c) => c.kind === route.add)!}
    <!-- Esc in it closes it, as Cancel does. -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <section class="pane" id="add-form" aria-label={choice.label} bind:this={addPane} onkeydown={onAddKey}>
      <SourcePane kind="Add a source" title={choice.label}>
        <div class="form">
          {#if route.add === 'page'}
            <p class="why">One article, kept in your library to read and highlight.</p>
            <form class="row" onsubmit={(e) => { e.preventDefault(); void savePage(); }} aria-label="Save a web page">
              <input class="input" type="url" bind:this={field} bind:value={pageUrl} required placeholder="Paste a page’s address" aria-label="Address of a web page to save"
                autocomplete="off" spellcheck="false" disabled={busy === 'page'} />
              <button class="btn primary" disabled={!!busy || !pageUrl.trim()}>{busy === 'page' ? 'Saving…' : 'Save'}</button>
              {@render cancel()}
            </form>
            <p class="why">From any tab: drag <a class="bookmarklet" href={bookmarklet(location.origin)} onclick={(e) => { e.preventDefault(); toast('Drag it to your bookmarks bar'); }}
              title="Drag to your bookmarks bar">Save to loam</a> to your bookmarks bar.</p>
          {:else if route.add === 'feed'}
            <p class="why">A site you follow: each new post comes into Unread, and its latest 10 come in now. loam looks about once an hour.</p>
            <form class="row" onsubmit={(e) => { e.preventDefault(); void follow(feedUrl); }} aria-label="Follow a feed">
              <input class="input" type="url" bind:this={field} bind:value={feedUrl} required placeholder="A feed, or just the site’s address" aria-label="Feed or site address"
                autocomplete="off" spellcheck="false" disabled={busy === 'feed'} />
              <button class="btn primary" disabled={!!busy || !feedUrl.trim()}>{busy === 'feed' ? 'Following…' : 'Follow'}</button>
              {@render cancel()}
            </form>
            {#if choices.length}
              <div class="notice ask" role="status">
                <p>That site has several feeds. Which one?</p>
                <ul class="choices" aria-label="Feeds on that site">
                  {#each choices as c (c.url)}
                    <li><button class="btn" onclick={() => follow(c.url)} disabled={!!busy}>Follow</button><span class="choice"><strong>{c.title || 'Untitled feed'}</strong> <span class="mono">{c.url}</span></span></li>
                  {/each}
                </ul>
              </div>
            {/if}
            <p class="why">Many at once?
              <label class="file">{busy === 'opml' ? 'Importing…' : 'Import OPML'}<input bind:this={opml} type="file" accept=".opml,.xml,text/xml,application/xml,text/x-opml"
                onchange={(e) => importOpml(e.currentTarget.files?.[0])} disabled={!!busy} aria-label="Import feeds from an OPML file" /></label>
              {#if feeds.length} · <a href="/ui/api/reading/feeds/opml" download="loam-feeds.opml">Export OPML</a>{/if}</p>
          {:else}
            {#if address}
              <p class="why">Newsletters come by mail. Subscribe with the address of the Reader’s mailbox, or forward one there: each issue comes into Unread.</p>
              <div class="row">
                <input class="input mono" readonly value={address} bind:this={field} aria-label="The Reader’s mailbox address" onfocus={(e) => e.currentTarget.select()} />
                <button class="btn primary" onclick={() => copy(address!)}>Copy</button>
                {@render cancel()}
              </div>
            {:else if loaded}
              <p class="why">Newsletters come by mail, to the Reader’s mailbox. It isn’t set up yet:
                <a href="#/reader/settings">set one up in the Reader’s settings</a>.</p>
              <div class="row">{@render cancel()}</div>
            {/if}
          {/if}
        </div>
      </SourcePane>
    </section>
  {/if}
  <section class="pane" aria-label="Source" hidden={!!route.add} bind:this={sourcePane}>
    {#if !pane}
      <p class="pick">Pick a source to see what it brought in and manage it.</p>
    {:else if pane.kind === 'feed' && feed}
      <SourcePane kind="Feed" title={feed.name} lines={[
        { text: feed.url, mono: true },
        { text: `${feedStatus(feed)}${feed.enabled && feed.ok_at ? ` · fetched ${ago(feed.ok_at)}` : ''}`, bad: feed.enabled && feed.health !== 'ok' && feed.health !== 'new' },
      ]}>
        {#snippet actions()}
          {#if renaming}
            {@render renameForm(feed.name)}
          {:else if asking}
            <span>Stop following it? Its documents stay.</span>
            <button class="btn quiet" onclick={() => (asking = false)}>Keep</button>
            <button class="btn danger" onclick={() => unfollow(feed)} disabled={!!busy}>Unfollow</button>
          {:else}
            <button class="btn" onclick={() => { renaming = true; name = feed.name; }}>Rename</button>
            <button class="btn" onclick={() => patchFeed(feed, { enabled: !feed.enabled })} disabled={!!busy}>{feed.enabled ? 'Pause' : 'Resume'}</button>
            <button class="btn quiet danger" onclick={() => (asking = true)}>Unfollow</button>
          {/if}
        {/snippet}
        {@render latest('Latest from it')}
      </SourcePane>
    {:else if pane.kind === 'newsletter' && newsletter}
      {@const n = newsletter}
      <SourcePane kind="Newsletter" title={n.name} lines={[
        { text: n.sender, mono: true },
        { text: `${n.documents} issue${n.documents === 1 ? '' : 's'}${n.first_at ? ` since ${dayLabel(dateIn(n.first_at, board.tz), board.today())}` : ''}${n.last_at ? ` · the last ${ago(n.last_at)}` : ''}` },
        ...(unsubscribedNote(n) ? [{ text: unsubscribedNote(n)! }] : []),
      ]}>
        {#snippet actions()}
          {#if renaming}
            {@render renameForm(n.name, n.from_name ?? n.sender)}
          {:else if opened}
            <span role="status">Unsubscribed in the {opened.how === 'mailto' ? 'mail' : 'page'} that opened?</span>
            <button class="btn primary" onclick={() => patchNewsletter(n, { unsubscribed: true, how: opened!.how })} disabled={!!busy}>Yes, mark it</button>
            <button class="btn quiet" onclick={() => (opened = null)}>Not yet</button>
          {:else}
            <button class="btn" onclick={() => { renaming = true; name = n.name; }}>Rename</button>
            {#if n.unsubscribed_at}
              <button class="btn quiet" onclick={() => patchNewsletter(n, { unsubscribed: false })} disabled={!!busy}>Subscribed again</button>
            {:else if instead}
              <!-- One-Click didn't work: the sender's own page or mail, a link you open. -->
              <a class="btn" href={instead.url} target={instead.how === 'mailto' ? undefined : '_blank'} rel="noopener noreferrer"
                onclick={() => { opened = { how: instead!.how }; instead = null; }}>
                Unsubscribe at the sender’s</a>
              <span class="hint" role="status">{instead.reason ?? 'One-Click didn’t work'}.</span>
            {:else if n.unsubscribe.how === 'one_click'}
              <button class="btn" onclick={() => oneClick(n)} disabled={!!busy}>{busy === `leave-${n.sender}` ? 'Unsubscribing…' : 'Unsubscribe'}</button>
              <span class="hint">{wayOutHint(n.unsubscribe)}</span>
            {:else if n.unsubscribe.how && openable(n.unsubscribe.url)}
              <!-- A mail opens your mail client: no new tab, which some browsers leave empty. -->
              <a class="btn" href={n.unsubscribe.url} target={n.unsubscribe.how === 'mailto' ? undefined : '_blank'} rel="noopener noreferrer"
                onclick={() => (opened = { how: n.unsubscribe.how === 'mailto' ? 'mailto' : 'link' })}>Unsubscribe</a>
              <span class="hint">{wayOutHint(n.unsubscribe)}</span>
            {:else}
              <span class="hint">{wayOutHint({ ...n.unsubscribe, how: null })}</span>
            {/if}
          {/if}
        {/snippet}
        {@render latest('Latest issues')}
      </SourcePane>
    {:else if pane.kind === 'pages'}
      <SourcePane kind="Pages you save" title="Saved pages"
        lines={[{ text: pages === null ? '' : `${pages} saved, from the Reader or the bookmarklet` }]}>
        {#snippet actions()}
          <button class="btn primary" onclick={() => pickAdd('page')}>Save a page</button>
          <a class="btn bookmarklet" href={bookmarklet(location.origin)} onclick={(e) => { e.preventDefault(); toast('Drag it to your bookmarks bar'); }}
            title="Drag to your bookmarks bar">Save to loam</a>
        {/snippet}
        {@render latest('Latest you saved')}
      </SourcePane>
    {:else}
      <p class="pick">{loaded ? 'Loading…' : ''}</p>
    {/if}
  </section>
  {/snippet}
</ListPane>

{#snippet cancel()}<button class="btn quiet" type="button" onclick={() => pickAdd(null)}>Cancel</button>{/snippet}

{#snippet renameForm(current: string, reset?: string)}
  <form class="row rename" onsubmit={rename} aria-label="Rename {current}">
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" bind:value={name} aria-label="Name of {current}" maxlength="200" autofocus required={!reset} placeholder={reset} />
    <button class="btn primary" disabled={!!busy}>Save</button>
    <button class="btn quiet" type="button" onclick={() => (renaming = false)}>Cancel</button>
  </form>
  {#if reset}<p class="hint">Leave it empty for its own name, {reset}.</p>{/if}
{/snippet}

{#snippet latest(title: string)}
  <h2 class="latest">{title}{#if docs && docsTotal > docs.length}<span class="n"> · {docs.length} of {docsTotal}</span>{/if}</h2>
  {#if docs === null}
    <p class="muted">Loading…</p>
  {:else if !docs.length}
    <p class="muted">Nothing yet.</p>
  {:else}
    <ul class="docs" bind:this={rows}>
      {#each docs as d (d.id)}<li><DocItem {d} href={readerHref(d.id, false, pane && fromPane(paneHref(pane)))} /></li>{/each}
    </ul>
  {/if}
{/snippet}

<style>
  /* The frame is ListPane's (docs/UI.md rules 8, 9), as the Reader's Inbox tab has it. */
  .tools { margin-bottom: var(--s4); }
  .pane { overflow: auto; background: var(--paper); color: var(--paper-ink); font-family: var(--sans); container-type: inline-size; }
  .pick { margin: var(--s7) auto; max-width: 40ch; text-align: center; color: var(--ink-3); }
  .form { display: grid; gap: var(--s3); }
  .why { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .row .input { flex: 1; min-width: 12ch; }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .ask { display: grid; gap: var(--s2); }
  .ask p { margin: 0; }
  .choices { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  .choices li { display: flex; gap: var(--s2); align-items: center; min-width: 0; }
  .choice { min-width: 0; overflow-wrap: anywhere; font-size: var(--fs-sm); }
  .bookmarklet { cursor: grab; }
  .file { position: relative; color: var(--accent); cursor: pointer; text-decoration: underline; }
  .file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%; }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .rename { width: 100%; }
  .rename .input { max-width: 360px; }
  .latest { margin: 0 0 var(--s2); font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-3); }
  .latest .n { font-weight: 400; letter-spacing: 0; text-transform: none; }
  .docs { list-style: none; margin: 0 calc(-1 * var(--s2)); padding: 0; display: grid; gap: 2px; }
</style>
