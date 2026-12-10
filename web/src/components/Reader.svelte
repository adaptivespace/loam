<script lang="ts">
  // Reader: your library at #/reader (loam's own), a document at #/reader/<id>, at one of its highlights at
  // #/reader/<id>?h=<highlight id>, its highlights view at #/reader/<id>/highlights. The focused reader of the mockup,
  // now real: the reading list's Inbox, or a search; a calm
  // page, as in the focused-reader mockup: serif on warm paper, its own labels in DM Sans, a progress line, text
  // that fades at the edges, a chevron that bobs near its end. The mockup's Serif / Sans and Bar on / off were there for
  // testing only, and aren't taken over.
  // Opening a document marks it read.
  // Select a passage, across paragraphs too, and it's highlighted when the selection ends, its edges snapped to whole
  // words and balanced quotes first, as the page then shows it, with Undo: it's kept, and shows, at
  // once. Highlights are painted with the CSS Custom Highlight API, so the article's DOM is never
  // touched. At the end of the text the article fades into its highlights view: "Highlights", the title, your
  // highlights (HighlightItem: tap one and a drawer beneath it takes a note and has its other actions, Edit passage
  // among them, which edits it in the article), then one row for when you're done: Archive, Delete, which asks
  // first, inline, as a highlight's does, Share, the header's link, and Next. There is no Later: a document is in
  // the Inbox, in Archive, or deleted. Deleted, the next article opens, or the list, and a toast says what went.
  // Scrolling up at the view's top fades back to the article. Swipe a list item left to archive it.
  // Archive and Delete are at the article's top too, after Share in the line under its title, as quiet text: the
  // foot's own (`archiveOpen`, `remove`, the one `asking` and `busy`), so a list is cleared from wherever an article is
  // opened. In Archive, Unarchive in place of Archive moves it back to the Inbox, where you stay. Delete asks inline,
  // there and not at the foot too. The foot's rules, and where it goes after: from Highlights on through its list, from
  // a favorite Archive back to it and Delete to Favorites. None in a read-only library, where the foot's Archive only
  // says why; a book has no article, so none. Add to knowledge is the foot's alone. Narrow, they take a line of their
  // own under the byline.
  // Add to knowledge, beside Archive at the view's foot: queues the article for the curator's evening run, with one
  // short "Why it matters" behind its arrow, which says whether your highlights will lead. It reads Queued for tonight
  // with Undo until a run takes it, then Curator working; it doesn't archive. An article already filed unchanged says
  // so rather than going back in the queue. It shows once you have
  // an agent; until a run would take the article (`available`: the job's agent, its Reading, its vault grant and its
  // repeating task), Add to knowledge opens the guided setup over the Reader instead (KnowledgeSetup.svelte), which
  // queues it once it's set up, and one queued meanwhile says it waits for the setup, with Finish setup. Once a run reported it,
  // "What this article added" sits below the highlights: each note the run added or updated, with its type, a link into
  // Knowledge and its one sentence on what changed, and a question it left you, linked to Needs you where it's resolved;
  // the latest report, the earlier ones folded under it. Its list row says it in short ("Added 1 note, updated 2"), with
  // See what, which opens the view at the receipt (#/reader/<id>/highlights?added). All of it the curator's words, or
  // the open web's: text, never HTML.
  // The list has two tabs: the Inbox, and Sources (ReaderSources.svelte, at #/reader/sources), where a page is
  // saved, a feed followed and a newsletter got, and each is managed. Arriving at #/reader/save?url=… (the
  // bookmarklet, later Android's Share) opens Sources' Save a page, filled in for you to Save, never saved by the link
  // alone, since any site can link there (ADR 0028). A document a feed brought in carries the feed's name in the list,
  // and the list can show one feed's documents; a newsletter's issue, the name you gave it.
  // The documents with highlights and the daily review are the Highlights page's (Highlights.svelte): its By
  // document list opens a document's highlights view here, at #/reader/<id>/highlights?from=highlights. A document
  // opened so stays in Highlights: that list is beside it (HighlightsList.svelte), Next, Archive and Delete go on through
  // it, and its way back is #/highlights, where it goes too when the document is gone (404). One opened from a favorite,
  // its article at the passage or its highlights view (?from=favorites/<key>), has Favorites' list beside it, that
  // favorite marked, and its way back is that favorite; it has no Next (Favorites lists highlights, not documents), and
  // Archive goes back to the favorite, Delete (its favorite gone with it) to Favorites. A highlight you took out of
  // review says so in that view, with Put back. Each has its star (HighlightItem), and while one is a
  // favorite, the view offers Favorites only. Favorites' Edit passage opens the article with that favorite's
  // passage being edited (?edit&from=favorites/<key>), and Save or Cancel go back to the favorite. One opened from a
  // source's pane, Highlights' or the Reader's Sources (?from=sources/<key>), has that pane as its way back,
  // "‹ <the source's name>", on a desktop too, and otherwise goes on as one from Documents, or from the Inbox.
  // Its keys, not the article's: ↓/j and ↑/k from highlight to highlight, Enter or o its drawer, n its note, f its
  // star, Esc closes the drawer, else on a phone (or from a source's pane) goes back.
  // A click on a web link in the article's text opens a menu at it, on a phone a sheet at the pane's foot as
  // editing a passage has: Save to loam saves it in the background, you stay where you are, and a toast says so, with
  // Open; Open in browser opens it in a new tab, as a link did before. A mail link, and a click with a modifier, are the
  // browser's, as before.
  // A book (`highlights_only`, its highlights its content) has no article: any address of it opens its highlights
  // view, in Highlights (`from=highlights` unless it came from a favorite), with no way back to an article, no Archive
  // (it's there for good), no Share, no Edit passage and no Show in article; its highlights in the order of their
  // location.
  import { onDestroy, onMount, tick, untrack } from 'svelte';
  import { cubicInOut } from 'svelte/easing';
  import { fade } from 'svelte/transition';
  import { api, HttpError } from '../lib/api';
  import { menuHref, sanitizeArticle } from '../lib/article';
  import { BY_DOCUMENT, editOf, FAVORITES, favoriteFrom, favoriteHref, favoriteOf, fromHighlights, fromOf, keyOf, paneOf, readerHref, stateKey, stepTo, type Highlight as Hl } from '../lib/highlights';
  import { SOURCE_NAMES, sourceOf } from '../lib/highlightsources';
  import { highlightSources } from '../lib/highlightsources.svelte';
  import { byDocument, favorites, highlightsTitle, returnTo } from '../lib/highlights.svelte';
  import { bind } from '../lib/keys';
  import { axisOf, bylineParts, hintOf, kindOf, leadLine, locate, model, normalize, nudge, passageOf, reachedEnd, REASON_MAX, snap, spotOf, swiped, UNSCROLLED, unreadSaid, type Doc, type Edge, type KnowledgeState, type Model, type PaneAt, type Piece } from '../lib/reading';
  import { reading } from '../lib/reading.svelte';
  import { ago } from '../lib/format';
  import { addedLabel, madeLabel, needsHref, noteHref, outcomeLabel, type Filing } from '../lib/knowledge';
  import { readerNote, type Inbox } from '../lib/readerinbox';
  import { savedError, savedNote, sharedUrl, SAVE_ROUTE, type Saved } from '../lib/readerfeeds';
  import { readerFeeds } from '../lib/readerfeeds.svelte';
  import { ADD_CHOICES, addHref, SOURCES, sourcesRoute, type Newsletter } from '../lib/readersources';
  import { dismiss, toast, toasts } from '../lib/toasts.svelte';
  import '../mockups/fonts';
  import DocItem from './DocItem.svelte';
  import HighlightItem, { PASSAGE } from './HighlightItem.svelte';
  import ActionOverlay, { type Choice, type Tool } from './ActionOverlay.svelte';
  import ListPane from './ListPane.svelte';
  import HighlightsList from './HighlightsList.svelte';
  import Icon from './Icon.svelte';
  import InkMenu from './InkMenu.svelte';
  import KnowledgeSetup from './KnowledgeSetup.svelte';
  import ListTabs from './ListTabs.svelte';
  import ReaderSources from './ReaderSources.svelte';
  import ShareLink from './ShareLink.svelte';

  // The sanitiser's block tags (TAGS in loam/integrations/html.py), a <br> aside: a break in the text. The same list is
  // html.py's _Article.BLOCKS (tests/test_library.py checks).
  const BLOCKS = 'p, div, h1, h2, h3, h4, h5, h6, blockquote, pre, ul, ol, li, table, thead, tbody, tr, th, td, figure, figcaption, hr';
  const PAINT = 'reader';
  const FLASH = 'reader-flash';
  const EDIT = 'reader-edit';

  let hash = $state(location.hash);
  const route = $derived(hash.match(/^#\/reader\/([0-9a-z]{20,40})(\/highlights)?(?:\?h=([0-9a-z]{20,40})|\?edit(?=&from=favorites\/)|\?(added))?(?:[?&]from=[^&]+)?$/));
  const openId = $derived(route?.[1] ?? null);
  const sources = $derived(!!sourcesRoute(hash)); // the Sources tab: ReaderSources, not the reading list
  const atEnd = $derived(!!route?.[2]); // its highlights view, over the article
  const target = $derived(route?.[3] ?? null); // a highlight to take you to
  const toReceipt = $derived(atEnd && route?.[4] === 'added'); // its list row's See what: the view, at what it added
  const cameFrom = $derived(fromOf(hash)); // opened from Highlights: its Documents list, a favorite, or a source
  const fromHl = $derived(fromHighlights(hash)); // not from the Reader's Sources
  const fav = $derived(favoriteFrom(cameFrom)); // the favorite's key: Favorites' list is beside it, the favorite marked
  const list = $derived(fromHl ? byDocument : reading); // the list Next, Archive and Delete go on through (none from a favorite)
  /** Another document here, where this one came from: from Documents its highlights view, as that list opens them. */
  const hrefOf = (id: string) => readerHref(id, fromHl, cameFrom);
  /** The source's pane it was opened from, Highlights' or the Reader's, and the source's name, as Sources lists it:
   *  its way back. Until the name is known (an integration's, a feed's, a newsletter's), "Sources". */
  const fromPane = $derived(paneOf(cameFrom));
  let letter = $state<Pick<Newsletter, 'sender' | 'name'> | null>(null); // a newsletter's name: the Reader doesn't list them
  const paneName = $derived.by(() => {
    if (!fromPane) return null;
    const key = sourceOf(fromPane);
    const at = sourcesRoute(fromPane)?.pane;
    const name = typeof key === 'string' ? SOURCE_NAMES[key]
      : key !== null ? highlightSources.integrations?.find((i) => i.id === key)?.name
      : at?.kind === 'feed' ? feeds.find((f) => f.id === at.id)?.name
      : at?.kind === 'newsletter' ? (letter?.sender === at.sender ? letter.name : null)
      : at?.kind === 'pages' ? 'Saved pages' : null; // a pane Sources can't show (newsletter/foo): "Sources"
    return name ?? 'Sources';
  });
  $effect(() => {
    const at = fromPane ? sourcesRoute(fromPane)?.pane : null;
    const integration = !!fromPane && typeof sourceOf(fromPane) === 'number';
    untrack(() => {
      if (at?.kind === 'newsletter') void api.get<Newsletter>(`/reading/newsletters/${encodeURIComponent(at.sender)}`).then((n) => (letter = n), () => {});
      else if (integration && !highlightSources.integrations) void highlightSources.load().catch(() => {});
    });
  });
  /** The way back: the favorite it came from, a source's pane, Documents, or the reading list.
   *  staff-engineer: a favorite's address stops naming one when its star is taken back (here, or elsewhere): back
   *  there, Favorites says "This highlight isn't among your favorites". Rare, and honest; the upgrade is a way back to
   *  the list when the favorite isn't found (Highlights.svelte's `wait`). */
  const home = $derived(fav ? favoriteHref(fav) : fromPane ?? (fromHl ? BY_DOCUMENT : '#/reader'));
  const homeName = $derived(fav ? 'Favorites' : paneName ?? (fromHl ? 'Highlights' : 'Reader'));
  /** Where to go once the document is gone (deleted, or a 404): its favorite went with it, so Favorites, else home. */
  const goneTo = $derived(fav ? FAVORITES : home);
  const doc = $derived(openId ? reading.open[openId] ?? null : null);
  const listed = $derived(openId ? list.docs.find((d) => d.id === openId) ?? null : null);
  const shown = $derived<Doc | null>(doc ?? listed);
  const where = $derived(shown ? bylineParts(shown) : []); // the byline: its author, then its site
  const book = $derived(!!shown?.highlights_only); // no article: its highlights view only
  $effect(() => {
    if (!book || !openId || atEnd) return;
    const from = cameFrom ?? 'highlights'; // a task's or a search hit's ?h= kept: the view lands on that highlight
    untrack(() => location.replace(target ? `${readerHref(openId, true)}?h=${target}&from=${from}` : readerHref(openId, true, from)));
  });
  const html = $derived(doc?.html ? sanitizeArticle(doc.html, doc.title, doc.category === 'email') : ''); // a newsletter's mail
  const library = $derived(reading.listing?.library ?? null);
  const unread = $derived(unreadSaid(reading.listing ? reading.docs : null, reading.more)); // the list's meta line and its strip
  const writable = $derived(!!library?.writable);
  const readOnly = $derived(!!library && !library.writable); // known to be: not while the listing is still on its way
  // From a favorite there's no next: Favorites lists highlights, not documents, and the next may be this one's.
  const next = $derived.by(() => {
    if (fav) return null;
    const i = list.docs.findIndex((d) => d.id === openId);
    return i >= 0 && i + 1 < list.docs.length ? list.docs[i + 1] : null;
  });

  let loading = $state(false);
  let progress = $state(0);
  let pane: HTMLElement | undefined = $state();
  let body: HTMLElement | undefined = $state();
  let unplaced = $state<Record<string, boolean>>({});
  let opened = $state<string | null>(null); // the highlight whose drawer is open, by its passage (stateKey): one at a time
  let busy = $state(''); // the top's and the foot's: either running disables both
  // Delete asks first, where it was asked: at the article's top or its foot, never both at once.
  type Where = 'top' | 'foot';
  let asking = $state<Where | null>(null);
  const askButton = $state<Partial<Record<Where, HTMLButtonElement>>>({});
  const archiveButton = $state<Partial<Record<Where, HTMLButtonElement>>>({}); // the top's turns into Unarchive in Archive
  const keepButton = $state<Partial<Record<Where, HTMLButtonElement>>>({});
  const tops = $derived(!!doc && writable); // Archive and Delete at the top: wherever the foot's work, Highlights and a favorite too
  let q = $state(reading.q);
  let m: Model | null = null;
  let nodes: Text[] = [];
  const spans = new Map<string, [number, number]>(); // where each highlight is painted, by its passage (stateKey)
  let article: HTMLElement | undefined = $state();
  let mine: HTMLElement | undefined = $state(); // the article's list of your highlights

  // The Reader's mailbox: Check mail looks in it now, and the list shows what came in.
  let inbox = $state<Inbox | null>(null);
  let checking = $state(false);
  const inboxNote = $derived(readerNote(inbox));
  const loadInbox = async () => (inbox = (await api.get<{ inbox: Inbox | null }>('/reading/inbox')).inbox);
  // On the Sources tab in place of the address, as its own choices do: the form in the pane, over the source there, which
  // is back when it closes. From the Inbox, a step to Sources, for Back.
  const addChoices = $derived<Choice[]>(ADD_CHOICES.map((c) => ({ label: c.label, icon: c.icon, href: addHref(c.kind, null, sourcesRoute(hash)?.pane), replace: sources })));
  const mailTools = $derived<Tool[]>(inbox && !sources
    ? [{ label: checking ? 'Checking mail…' : 'Check mail', icon: 'sync', on: checking, onclick: () => void checkMail() }] : []);
  async function checkMail() {
    if (checking) return;
    checking = true;
    try {
      await api.post('/reading/inbox/sync');
      for (let n = 0; n < 60 && (await loadInbox())?.syncing; n++) await new Promise((r) => setTimeout(r, 500));
      await reading.load();
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t check the Reader’s mailbox', { tone: 'error' });
    } finally {
      checking = false;
    }
  }

  // Feeds: a document a feed brought in carries its name, and the list can show one feed's. Saving a page
  // is Sources'; a link in an article saves in the background. The feeds are lib/readerfeeds.svelte's, one
  // list with Sources', watched while the Reader shows: a first fetch that lands reloads the list, on either tab.
  const feeds = $derived(readerFeeds.list);
  let feedFilter = $state<number | null>(reading.feed);
  const feedName = (d: Doc) => (d.feed_id ? feeds.find((f) => f.id === d.feed_id)?.name ?? d.site_name : null);

  const postSave = (url: string) => api.post<Saved>('/reading/save', { url });
  function pickFeed(value: string) {
    feedFilter = reading.feed = value ? Number(value) : null;
    void reading.load();
  }
  // Arriving at #/reader/save?url=… (the bookmarklet, Android's Share) opens Sources' Save a page with the address filled
  // in: Save (or Enter) saves it, never the link alone (ADR 0028).
  $effect(() => {
    if (!hash.startsWith(SAVE_ROUTE)) return;
    const url = sharedUrl(hash);
    untrack(() => location.replace(addHref('page', url)));
  });

  // The feeds again each time the reading list shows, Sources having followed, renamed or unfollowed one meanwhile.
  $effect(() => {
    if (!sources) untrack(() => void readerFeeds.load().catch(() => {}));
  });
  onMount(() => {
    void loadInbox().catch(() => {});
    const onHash = () => (hash = location.hash);
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      void reading.load();
    };
    window.addEventListener('hashchange', onHash);
    document.addEventListener('visibilitychange', onVisible);
    void reading.load();
    const unwatch = readerFeeds.watch();
    return () => {
      unwatch();
      window.removeEventListener('hashchange', onHash);
      document.removeEventListener('visibilitychange', onVisible);
    };
  });
  let destroyed = false; // gone (the sidebar, Back) while Archive or Delete waited: they don't navigate from here then
  onDestroy(() => {
    destroyed = true;
    unfollow();
    if ('highlights' in CSS) [PAINT, FLASH, EDIT].forEach((name) => CSS.highlights.delete(name));
    // Left for Highlights, by Back, the way back or the sidebar: the row there of what it showed takes the
    // focus, so the keys go on from it. By the document it last showed, not the address, which is the next page's now.
    returnTo.row = rowAt(location.hash);
  });
  /** The document shown, opened from Highlights or a source's pane: its row there (its address in that list), and that
   *  pane's address. Kept as the address leaves the Reader. */
  let came: { id: string; row: string; pane: string | null } | null = null;
  $effect(() => {
    if (!hash.startsWith('#/reader')) return;
    if (sources) returnTo.row = rowAt(hash); // back at the Reader's Sources, still the Reader: ReaderSources takes it
    came = openId && cameFrom ? { id: openId, row: hrefOf(openId), pane: fromPane } : null;
  });
  /** The row, at `to`, of the document shown: Documents', a favorite's (its address), or that of the
   *  source's pane it was opened from; none anywhere else. */
  function rowAt(to: string) {
    if (!came) return null;
    return to === BY_DOCUMENT ? readerHref(came.id, true, 'highlights') : favoriteOf(to) ? to : to === came.pane ? came.row : null;
  }

  // The article and its highlights view are one page: opening or leaving the view doesn't load it again.
  $effect(() => {
    const id = openId;
    if (id) untrack(() => void openDoc(id));
  });

  async function openDoc(id: string) {
    unfollow();
    linkMenu = null;
    progress = 0;
    opened = null;
    editing = null;
    asking = null;
    pane?.scrollTo({ top: 0 });
    view?.scrollTo({ top: 0 });
    paneAt = UNSCROLLED;
    loading = true;
    try {
      await reading.get(id);
      void reading.markOpened(id).then((done) => { if (!done.ok && done.code === 'gone') toast(done.message, { tone: 'error' }); });
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t open this document', { tone: 'error' });
      if (err instanceof HttpError && err.status === 404) location.hash = goneTo; // from Highlights, back there
    } finally {
      loading = false;
    }
  }

  // --- the text model and the paint ---------------------------------------------------------------------------------

  $effect(() => {
    void html;
    void doc?.highlights;
    void target;
    void loading;
    void tick().then(paint);
  });

  // An image loam has no copy of answers 404: it goes, rather than showing as broken. `error` doesn't bubble, so the
  // article listens while it captures (the CSP forbids inline handlers).
  $effect(() => {
    const el = body;
    if (!el) return;
    const gone = (e: Event) => { if (e.target instanceof HTMLImageElement) e.target.hidden = true; };
    el.addEventListener('error', gone, true);
    return () => el.removeEventListener('error', gone, true);
  });

  // Where the pane was last seen, to tell a scroll you made from the browser's own: taken at every scroll
  // event, whatever made it (taken to a passage too, so a clamp once that's over is measured from where it left you);
  // and whenever the article's size changes, as an image or a drawer comes or goes, which changes the end with no
  // scroll event of its own when nothing clamps. Its observer runs after layout, before the next frame's scroll events.
  const placeOf = (p: HTMLElement): PaneAt => ({ top: p.scrollTop, gap: p.scrollHeight - p.clientHeight - p.scrollTop });
  let paneAt: PaneAt = UNSCROLLED;
  $effect(() => {
    const el = article;
    const p = pane;
    if (!el || !p) return;
    const sized = new ResizeObserver(() => (paneAt = placeOf(p)));
    sized.observe(el);
    return () => sized.disconnect();
  });

  // The chevron below the text shows once the text's end is within 280 px of the page's foot.
  let near = $state(false);
  $effect(() => {
    const el = onward;
    const root = pane;
    if (!el || !root) return;
    const seen = new IntersectionObserver(([e]) => (near = e.isIntersecting), { root, rootMargin: '0px 0px 280px 0px' });
    seen.observe(el);
    return () => seen.disconnect();
  });

  /** The article's text nodes, each in the block that holds it; after a <br> the text is in another (a break there
   *  too). */
  function buildModel(): Model | null {
    if (!body) return null;
    const pieces: Piece[] = [];
    nodes = [];
    let block = 0;
    let last: Element | null = null;
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n instanceof HTMLBRElement) last = null;
      if (!(n instanceof Text)) continue;
      const el = n.parentElement?.closest(BLOCKS) ?? body;
      if (el !== last) [block, last] = [block + 1, el];
      pieces.push({ text: n.data, block });
      nodes.push(n);
    }
    return model(pieces);
  }

  function rangeOf(start: number, end: number): Range {
    const [ps, os] = m!.at[start];
    const [pe, oe] = m!.at[end - 1];
    const r = document.createRange();
    r.setStart(nodes[ps], os);
    r.setEnd(nodes[pe], oe + 1);
    return r;
  }

  /** The highlights painted, but the passage being edited, which is painted as such (`edited`). */
  function paint() {
    m = buildModel();
    spans.clear();
    const painted: Range[] = [];
    const missing: Record<string, boolean> = {};
    for (const h of doc?.highlights ?? []) {
      const at = m && locate(m, h.content, hintOf(h, m));
      if (!at) {
        missing[keyOf(h)] = true;
        continue;
      }
      spans.set(stateKey(h), at);
      if (stateKey(h) !== editing?.key) painted.push(rangeOf(...at));
    }
    unplaced = missing;
    if ('highlights' in CSS) CSS.highlights.set(PAINT, new Highlight(...painted));
    edited();
    if (m && !loading && doc && target) reveal(doc.highlights.find((x) => x.id === target), true);
  }

  // Under prefers-reduced-motion a jump, not a glide (as Column.svelte does).
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  let flashing: ReturnType<typeof setTimeout> | undefined;
  /** Take you to a highlight and flash it, by its passage, or else only near where its offset says it is: Show, the
   *  highlights view and a task's link land here. The flash's 1.6 s starts once the passage has arrived, so a
   *  busy page delays the flash rather than ending it before the passage is on screen. A link's `?h=` is spent
   *  once it has: the address is the article's again. */
  function reveal(h: Hl | undefined, linked = false) {
    const spot = h && m && spotOf(m, h);
    if (linked) {
      history.replaceState(history.state, '', readerHref(openId!, false, cameFrom));
      hash = location.hash;
    }
    if (!spot) return;
    const r = rangeOf(...spot.at);
    if (!spot.exact || !('highlights' in CSS)) return bring(r);
    bring(r, () => {
      CSS.highlights.set(FLASH, new Highlight(r));
      clearTimeout(flashing);
      flashing = setTimeout(() => CSS.highlights.delete(FLASH), 1600);
    });
  }

  /** The pane scrolled so the range is a third of the way down, and kept there while images above it load; `arrived`
   *  once it's there. Aimed again while the glide there may still be running, it's retargeted, smoothly: an
   *  instant scroll under a running glide landed as far past the passage as the glide moved on meanwhile, which a busy
   *  page made enough to lose it. The glide is over at a `scrollend` that finds the pane where it's aimed, clamped
   *  to the pane's ends (a passage in the first or last screen can't be a third of the way down), not at any: an earlier
   *  scroll's can come just after the glide starts. Once over, or already there, a re-aim jumps, as before: a
   *  glide then could outlast your wheel or `follow`'s 5 s. Under reduced motion, already there, or without `scrollend`
   *  (every re-aim glides), it has arrived at once. If you take the pane over first, it never does.
   *  staff-engineer: a `scrollend` short of the passage aims again rather than waiting on, so a layout change that no
   *  load or error reports (none known) still arrives, and flashes. It can't loop: a scroll to where the pane already is
   *  makes no `scrollend`, and the listener lasts only as long as `follow` (5 s, or until you take over). */
  function bring(r: Range, arrived = () => {}) {
    const p = pane;
    if (!p) return;
    const aim = () => r.getBoundingClientRect().top - p.getBoundingClientRect().top + p.scrollTop - p.clientHeight / 3;
    const there = () => Math.abs(p.scrollTop - Math.max(0, Math.min(aim(), p.scrollHeight - p.clientHeight))) < 1;
    let gliding = !reduced && !there();
    const waits = gliding && 'onscrollend' in p;
    const go = () => p.scrollTo({ top: aim(), behavior: gliding ? 'smooth' : 'auto' });
    go();
    const signal = follow(go);
    if (!waits || !signal) return arrived();
    p.addEventListener('scrollend', () => {
      if (!gliding) return;
      if (!there()) return go();
      gliding = false;
      arrived();
    }, { signal });
  }

  let unfollow = () => {};
  let guided = false; // the pane is being taken to a passage, not scrolled by you: its end doesn't open the highlights view
  /** Images above the passage load (or fail and hide) after it was scrolled to, and move it: it's kept in place at each,
   *  until you scroll, touch or type yourself, or for 5 s. `load` and `error` don't bubble: the article captures them.
   *  Answers the signal that ends with it, for listeners that last as long. */
  function follow(again: () => void): AbortSignal | undefined {
    unfollow();
    const el = body;
    const p = pane;
    if (!el || !p) return;
    guided = true;
    const following = new AbortController();
    const { signal } = following;
    const stop = () => unfollow();
    ['load', 'error'].forEach((e) => el.addEventListener(e, again, { capture: true, signal }));
    ['wheel', 'touchstart', 'pointerdown'].forEach((e) => p.addEventListener(e, stop, { passive: true, signal }));
    window.addEventListener('keydown', stop, { signal });
    const timer = setTimeout(stop, 5000);
    unfollow = () => {
      following.abort();
      clearTimeout(timer);
      guided = false;
      unfollow = () => {};
    };
    return signal;
  }

  /** A DOM position as a model position: in a text node directly, else the first text at or after it. */
  function posOf(node: Node | null, offset: number): number | null {
    if (!node || !m) return null;
    if (node.nodeType === Node.TEXT_NODE) {
      const i = nodes.indexOf(node as Text);
      return i < 0 ? null : m.from[i][offset];
    }
    const at = document.createRange();
    at.setStart(node, offset);
    const i = nodes.findIndex((n) => at.comparePoint(n, 0) >= 0);
    return i < 0 ? m.text.length : m.from[i][0];
  }

  // --- highlighting --------------------------------------------------------------------------------------------------
  // A selection in the article is highlighted when it ends, with no button: at once when the mouse's left button
  // lets go, else once it has settled: 500 ms after a Shift key's last change, 1 s after a finger's, since a phone's
  // handles adjust it after the finger lifts and send no event of their own. Only your input in the page arms that
  // settle, so a selection made otherwise (find in page, a screen reader, an extension, a script) is never highlighted;
  // nor is a right-click's or a Ctrl-click's (Look Up, Copy). A double-click's word is: Undo is the way back. The
  // selection stays, so it can still be copied; "Undo" in the toast undoes it (no modifier or setting). Changed again
  // while that toast shows (a handle, Shift with a click or an arrow, a third click), it replaces the highlight it made,
  // rather than adding one per adjustment; later, the one there keeps its id (the links), and a change adds another.
  // Only a press in the article's text
  // counts: a swipe in the list or a button never ends a selection. Its edges are snapped first (reading.ts's
  // `snap`: whole words, balanced quotes, no edge whitespace), and the selection is shown so: what you see is saved.
  // A finger counts when the selection changes within 1 s of its touch (a long press selects a word), or while its
  // settle runs (a handle dragged on): a scroll's touch arms nothing.
  // staff-engineer: a handle dragged after the settle fired is not highlighted (no page event says it's you). The
  // ceiling: Undo and select again; the upgrade, if phones show it, is to keep a touch's arming until its selection
  // collapses.
  const SETTLE_MS = 500;
  const TOUCH_SETTLE_MS = 1000;
  const TOUCH_WINDOW_MS = 1000;
  type Made = { doc: string; key: string; at: [number, number]; selection: number; kept?: boolean; toast?: number };
  let settle: ReturnType<typeof setTimeout> | undefined;
  let pressed = false; // the mouse's left button down in the article: its selection ends when it's let go
  let armed = false; // a key with Shift may be changing the selection: let it settle
  let finger = false; // the last pointer was a finger
  let touched = -Infinity; // when it touched
  let selection = 0; // one per selection, from the first character selected until it's collapsed again
  let made: Made | null = null; // what this selection last ended as
  let queue = Promise.resolve(); // one at a time, in the order the selections ended
  const told = new Set<string>(); // documents whose read-only toast was shown

  function stop() {
    clearTimeout(settle);
    settle = undefined;
  }
  function onPointerDown(e: PointerEvent) {
    if (linkMenu && !menu?.contains(e.target as Node)) closeMenu();
    finger = e.pointerType === 'touch';
    armed = false;
    if (finger) touched = performance.now();
    if (finger || e.button !== 0 || e.ctrlKey || !body?.contains(e.target as Node)) return;
    pressed = true;
    stop();
    if (editing && e.shiftKey) anchorFar(e.clientX, e.clientY);
  }
  /** A press in the article starts another selection, though the last one's collapse may not have been seen yet; Shift
   *  (extending it) and a second or third click (a word, a paragraph) don't. */
  function onMouseDown(e: MouseEvent) {
    if (e.button === 0 && e.detail <= 1 && !e.shiftKey && body?.contains(e.target as Node)) selection += 1;
  }
  function onPointerUp() {
    if (!pressed) return;
    pressed = false;
    stop();
    selected();
  }
  /** With Shift a key may select (an arrow, Home, End, a page key); any other (Ctrl+F, Tab) disarms. End, or Space at
   *  the end, opens the highlights view (`endKey`). Editing a passage, Esc cancels, Ctrl/Cmd+Enter saves, and in its bar
   *  Shift and an arrow move the selection's end (`extend`). */
  function onKeyDown(e: KeyboardEvent) {
    if (sources || covered) return; // no article, or one under the list: Sources' keys are its buttons' and links', the list's its own
    finger = false;
    armed = e.shiftKey;
    if (!editing && endKey(e)) return void e.preventDefault();
    if (!editing || e.isComposing) return;
    if (e.key === 'Escape') done();
    else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void save();
    else if (!extend(e)) return;
    e.preventDefault();
  }
  function onSelectionChange() {
    if (getSelection()?.isCollapsed ?? true) selection += 1;
    const settling = settle !== undefined;
    stop();
    const touch = finger && (settling || performance.now() - touched < TOUCH_WINDOW_MS);
    if (pressed || !(armed || touch)) return;
    settle = setTimeout(() => { settle = undefined; armed = false; selected(); }, finger ? TOUCH_SETTLE_MS : SETTLE_MS);
  }

  /** The selection ended: a passage in the article, highlighted unless it is one already. */
  function selected() {
    const sel = getSelection();
    if (!sel || sel.isCollapsed || !body || !m || !doc || !body.contains(sel.anchorNode) || !body.contains(sel.focusNode)) return;
    const a = posOf(sel.anchorNode, sel.anchorOffset);
    const f = posOf(sel.focusNode, sel.focusOffset);
    if (a === null || f === null) return;
    if (editing) return void take(a, f);
    const passage = passageOf(m, a, f);
    if (!passage) return;
    const { at, text: key } = passage;
    if (at[0] !== Math.min(a, f) || at[1] !== Math.max(a, f)) select(at, f < a);
    if (!writable) {
      if (readOnly && !told.has(doc.id)) toast('This library is read-only in loam');
      return void told.add(doc.id);
    }
    const before = made?.selection === selection && made.doc === doc.id ? made : null;
    if (before?.key === key) return; // ended again unchanged (a click elsewhere, a settle after the mouse let go)
    const replaces = before && before.at[0] < at[1] && at[0] < before.at[1] ? before : null;
    const mine: Made = (made = { doc: doc.id, key, at, selection });
    queue = queue.then(() => keep(mine, replaces)).catch(() => {});
  }

  /** The page's selection, [start, end) in the model; `backwards` keeps the end you were moving at the start. */
  function select(at: [number, number], backwards = false) {
    const r = rangeOf(...at);
    const [from, to] = [[r.startContainer, r.startOffset], [r.endContainer, r.endOffset]] as const;
    if (backwards) getSelection()?.setBaseAndExtent(to[0], to[1], from[0], from[1]);
    else getSelection()?.setBaseAndExtent(from[0], from[1], to[0], to[1]);
  }

  /** The highlight a selection made, as loam shows it now. */
  const kept = (mine: Made) => (mine.kept ? reading.open[mine.doc]?.highlights.find((x) => stateKey(x) === mine.key) : undefined);

  async function keep(mine: Made, replaces: Made | null) {
    const old = replaces && kept(replaces);
    if (replaces && old && toasts.some((t) => t.id === replaces.toast)) await undo(replaces); // its Undo still on offer
    if (reading.open[mine.doc]?.highlights.some((h) => stateKey(h) === mine.key)) return; // one already: nothing to do
    const done = await reading.highlight(mine.doc, mine.key);
    if (!done.ok) return void (done.code !== 'duplicate' && toast(done.message, { tone: 'error' }));
    mine.kept = true;
    mine.toast = toast('Highlighted', { action: { label: 'Undo', run: () => void undo(mine) } });
  }

  /** Undo a highlight a selection made: it's deleted. */
  async function undo(mine: Made) {
    const h = kept(mine);
    mine.kept = false;
    if (mine.toast) dismiss(mine.toast);
    const done = h ? await reading.remove(h) : null;
    if (done && !done.ok && done.code !== 'not_found') toast(done.message, { tone: 'error' });
  }

  // --- editing a passage ----------------------------------------------------------------------------------------
  // Edit passage, in a highlight's drawer: in the article, the passage becomes the selection, painted as being edited
  // and its two edges marked, ⌜ and ⌟; a bar at the foot of the pane moves either edge a word at a time (‹ ›, a phone's
  // precise way), with Cancel and Save. The browser's own handles (a phone's), Shift with a click or an arrow, or a new
  // selection move them too: once it settles, as a selection to highlight does, it's snapped as one is and is the passage
  // now; a selection let go of (a tap elsewhere) leaves it. Nothing is highlighted meanwhile. Save refuses a passage over
  // another highlight, and sends it (reading.passage): the highlight is kept, its id too; "Passage changed", with Undo. Esc cancels, Ctrl/Cmd+Enter saves. It starts in the highlights view, which gives way to
  // the article for it, and comes back when it's done, at that highlight.
  type Box = { x: number; y: number; h: number };
  // `returning`: started from a favorite, back to it once done, not to the highlights view.
  let editing = $state<{ doc: string; key: string; was: string; at: [number, number]; returning: boolean } | null>(null);
  let edges = $state<{ start: Box; end: Box } | null>(null);
  let said = $state(''); // the edges, for a screen reader
  let saving = $state(false);
  let bar: HTMLElement | undefined = $state();

  /** Start editing a highlight's passage, where the article has it. Whether it could. */
  function edit(h: Hl, returning = false): boolean {
    const at = m && doc && writable ? spans.get(stateKey(h)) : undefined;
    if (!at || !doc) return false;
    opened = null;
    editing = { doc: doc.id, key: stateKey(h), was: h.content, at, returning };
    paint();
    select(at);
    bring(rangeOf(...at));
    void tick().then(() => bar?.querySelector('button')?.focus({ preventScroll: true }));
    return true;
  }

  /** The passage being edited, painted and its edges marked; `selecting`: and the page's selection on it. */
  function edited(selecting = false) {
    const e = editing;
    if (!e || !m || e.doc !== doc?.id || !article) {
      if ('highlights' in CSS) CSS.highlights.delete(EDIT);
      return void (edges = null);
    }
    const r = rangeOf(...e.at);
    if ('highlights' in CSS) CSS.highlights.set(EDIT, new Highlight(r));
    const base = article.getBoundingClientRect();
    const first = rangeOf(e.at[0], e.at[0] + 1).getClientRects()[0];
    const last = [...rangeOf(e.at[1] - 1, e.at[1]).getClientRects()].at(-1);
    edges = first && last ? { start: { x: first.left - base.left, y: first.top - base.top, h: first.height },
      end: { x: last.right - base.left, y: last.top - base.top, h: last.height } } : null;
    const words = normalize(m.text.slice(...e.at)).split(' ');
    said = `From “${words[0]}” to “${words.at(-1)}”`;
    if (selecting) select(e.at);
  }

  // The marks follow the text when it reflows: the window resized, the article's size changed.
  $effect(() => {
    const el = body;
    if (!editing || !el) return;
    const again = () => edited();
    const seen = new ResizeObserver(again);
    seen.observe(el);
    return () => seen.disconnect();
  });

  /** A passage being edited, Shift with a click moves the edge nearer it: the selection is anchored at the other one
   *  first, as the browser extends a selection from its anchor.
   *  staff-engineer: a browser without caretPositionFromPoint (an older Safari) extends from the start, as it would
   *  anyway; the nudges still move either edge. The upgrade, if it matters there: WebKit's caretRangeFromPoint. */
  function anchorFar(x: number, y: number) {
    const p = document.caretPositionFromPoint?.(x, y);
    const at = editing && p ? posOf(p.offsetNode, p.offset) : null;
    if (editing && at !== null) select(editing.at, Math.abs(at - editing.at[0]) < Math.abs(at - editing.at[1]));
  }

  /** In the bar, Shift and an arrow still move the selection's end, as they do with no control focused (a focused
   *  button would take them): a character, with Alt or Ctrl a word, ↑ ↓ a line. It settles as a selection does.
   *  Whether it did. */
  function extend(e: KeyboardEvent): boolean {
    const dir = { ArrowLeft: 'backward', ArrowUp: 'backward', ArrowRight: 'forward', ArrowDown: 'forward' }[e.key];
    if (!e.shiftKey || !dir || !bar?.contains(e.target as Node)) return false;
    getSelection()?.modify('extend', dir, e.key.endsWith('Up') || e.key.endsWith('Down') ? 'line' : e.altKey || e.ctrlKey ? 'word' : 'character');
    return true;
  }

  /** A selection settled while a passage is edited: snapped, it's the passage now. */
  function take(a: number, f: number) {
    const at = editing && m ? snap(m.text, a, f) : null;
    if (!editing || !at) return;
    editing.at = at;
    edited(at[0] !== Math.min(a, f) || at[1] !== Math.max(a, f));
  }

  /** ‹ or ›: an edge a word earlier or later, kept in view. */
  async function shift(edge: Edge, by: -1 | 1) {
    if (!editing || !m) return;
    editing.at = nudge(m.text, editing.at, edge, by);
    edited(true);
    await tick();
    article?.querySelector(`.edge-${edge}`)?.scrollIntoView({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' });
  }

  /** Done: the selection goes, and the highlights view comes back, the focus on the highlight; started from a favorite,
   *  that favorite does, by its key, which an edit keeps. */
  function done(key = editing?.key) {
    const returning = editing?.returning;
    editing = null;
    getSelection()?.removeAllRanges();
    paint();
    if (!returning) return toView(key);
    const h = doc?.highlights.find((x) => stateKey(x) === key);
    location.hash = h ? favoriteHref(keyOf(h)) : home;
  }

  // Edit passage from a favorite: the address asks for it (`?edit`), and it starts once the article and the
  // library are here. The address is the article's then, spent as a `?h=` is, so neither Back nor a reload starts it
  // again; Save and Cancel go back to the favorite (`done`). Favorites can't know what the Reader does (the article's
  // text, where the passage is in it): one that can't start says why and goes back to the favorite, in place of this.
  const toEdit = $derived(editOf(hash));
  $effect(() => {
    const key = toEdit;
    if (key && doc && !loading && library) untrack(() => void tick().then(() => editAsked(key)));
  });
  function editAsked(key: string) {
    if (editOf(hash) !== key || !openId) return; // started already, or left
    history.replaceState(history.state, '', readerHref(openId, false, cameFrom));
    hash = location.hash;
    paint();
    const h = doc?.highlights.find((x) => keyOf(x) === key);
    if (h && edit(h, true)) return;
    toast(writable ? 'loam can’t find this passage in its copy of the article, so it can’t edit it' : 'This library is read-only in loam', { tone: 'error' });
    location.replace(home);
  }

  async function save() {
    const e = editing;
    if (!e || !m || !doc || saving) return;
    const content = normalize(m.text.slice(...e.at));
    if (content === stateKey({ content: e.was })) return done();
    if ([...spans].some(([k, [s, t]]) => k !== e.key && s < e.at[1] && e.at[0] < t)) {
      return void toast('This passage runs into another highlight; move its edges off it', { tone: 'error' });
    }
    const h = doc.highlights.find((x) => stateKey(x) === e.key);
    if (!h) {
      done();
      return void toast('This highlight isn’t here any more', { tone: 'error' });
    }
    saving = true;
    const sent = await reading.passage(h, content);
    saving = false;
    if (!sent.ok) return void toast(sent.message, { tone: 'error' });
    done(stateKey({ content }));
    toast('Passage changed', { action: { label: 'Undo', run: () => void back(e.doc, content, e.was).then(() => { if (e.returning) void favorites.reload(); }) } });
  }

  /** Undo: the passage as it was. */
  async function back(docId: string, now: string, was: string) {
    const h = reading.open[docId]?.highlights.find((x) => stateKey(x) === stateKey({ content: now }));
    const undone = h ? await reading.passage(h, was) : { ok: false as const, message: 'This highlight isn’t here any more' };
    if (!undone.ok) toast(undone.message, { tone: 'error' });
  }

  /** A highlight's drawer opened, or closed: opening one closes the other. */
  const toggled = (h: Hl) => (on: boolean) => {
    const k = stateKey(h);
    opened = on ? k : opened === k ? null : opened;
  };

  // --- a link in the article -----------------------------------------------------------------------------------
  // A plain click (or Enter) on a web link opens its menu, under the line of the link that was clicked, the focus on its
  // first item: the arrow keys move between the two, Escape closes it and the focus is back on the link, as it is after
  // either item; Tab closes it back on the link and moves on from there (WAI-ARIA's menu); a press outside it, a scroll
  // or a resize close it. A double click's second click opens nothing (the first's menu closes at its press); to
  // highlight a link's words, select across them. While a passage is edited, a link opens a new tab as before: the menu
  // would cover the editing bar on a phone. Saving, the menu closes at once: the toast comes when the save is done.
  let linkMenu = $state<{ href: string; link: HTMLAnchorElement; x: number; y: number; top: number } | null>(null);
  let menu: HTMLElement | undefined = $state();

  async function onArticleClick(e: MouseEvent) {
    const link = e.target instanceof Element ? e.target.closest('a') : null;
    const href = menuHref(link, e);
    if (!link || !href || !pane || editing) return; // the browser's, as before: a new tab or window
    e.preventDefault();
    if (e.detail > 1) return;
    const lines = [...link.getClientRects()];
    const line = lines.find((r) => e.detail && e.clientY >= r.top && e.clientY <= r.bottom) ?? lines[0];
    const box = pane.getBoundingClientRect();
    linkMenu = { href, link, x: line.left - box.left, y: line.bottom - box.top + 4, top: pane.scrollTop };
    await tick();
    if (!menu) return;
    // Kept inside the pane: moved left when it would run off its right, above the line when it would below its foot.
    const [w, h] = [menu.offsetWidth, menu.offsetHeight];
    linkMenu.x = Math.max(8, Math.min(linkMenu.x, box.width - w - 8));
    if (linkMenu.y + h > box.height - 8) linkMenu.y = line.top - box.top - h - 4;
    menu.querySelector<HTMLElement>('[role=menuitem]')?.focus({ preventScroll: true });
  }

  /** Closed; `back`: the focus back on its link (Escape, either item), without scrolling: you stay where you are. */
  function closeMenu(back = false) {
    const link = linkMenu?.link;
    linkMenu = null;
    if (back) link?.focus({ preventScroll: true });
  }

  /** Save to loam: in the background, where you are. Refused, the toast says why, and offers the browser instead. */
  async function saveLink(href: string) {
    closeMenu(true);
    try {
      const done = await postSave(href);
      toast(savedNote(done.saved, done.readable, done.document.title), { action: { label: 'Open', run: () => void (location.hash = `#/reader/${done.document.id}`) } });
      void reading.load(); // the list has it
    } catch (err) {
      toast(savedError(err), { tone: 'error', action: { label: 'Open in browser', run: () => void window.open(href, '_blank', 'noopener,noreferrer') } });
    }
  }

  // --- the highlights view -------------------------------------------------------------------------------------
  // At the end of the text (within 20 px), the article fades out and its highlights view fades in over it, 0.7 s with
  // ease (none with reduced motion); its address is #/reader/<id>/highlights, replaced, not pushed: the article and its
  // highlights are one page. The chevron (the Highlights button), End, and Space at the end open it too. Wheel up at its
  // top, a finger's pull down there of more than 40 px, or "Back to the article" fade back to the article, 150 px above
  // its end; overscroll-behavior keeps a phone's pull-to-refresh out of it. The focus goes to its title, and back where
  // it was, else to the Highlights button, where the article is left. Opened at its address (the Highlights page, a
  // link), the article is beneath it, and leaving it lands there too. It shows the document's one list of highlights, so
  // one made a moment ago is in it.
  // staff-engineer: a scroll that takes you to a passage (Show in article, a link's ?h=) never opens it, though it may
  // stop at the end; neither does a wheel there afterwards, which has nothing left to scroll. Nor does a scroll the
  // browser makes by itself (reading.ts's reachedEnd): a clamp, scroll anchoring or a layout shift, measured from
  // the pane's place, which is taken again at each scroll event and whenever the article or the window is resized.
  // Chrome's order of those is tested; iOS Safari's isn't. The chevron, End and Space still do; the upgrade, if it's
  // missed, is to open it on a wheel down at the end.
  const FADE_MS = 700;
  const END_PX = 20;
  const BACK_PX = 150;
  const PULL_PX = 40;
  let view: HTMLElement | undefined = $state();
  let heading: HTMLElement | undefined = $state();
  let onward: HTMLElement | undefined = $state(); // the chevron, the Highlights button
  let from: HTMLElement | null = null; // what had the focus in the pane when the view opened
  let toward: string | undefined; // the highlight to focus when it opens, by its passage: the one just edited
  let away = false; // left to show or edit a passage: the article goes there, not to its end
  let pull: number | null = null; // where a finger touched the view
  // Favorites only: the view's own filter, offered while the document has a favorite, and off for another one.
  let favoritesOnly = $state(false);
  const onlyStarred = $derived(favoritesOnly && !!doc?.highlights.some((h) => h.favorite));
  const hls = $derived(!doc ? [] : onlyStarred ? doc.highlights.filter((h) => h.favorite) : doc.highlights); // the view's
  $effect(() => {
    void openId;
    favoritesOnly = false;
  });
  // From a favorite, Favorites' list is beside it, without the Highlights page's paper, which loads it there
  // (Favorites.svelte): loaded as it opens, read on till it has that favorite (one past the first page, as Highlights
  // does), and again when a highlight here changes (a star, a note, a delete).
  $effect(() => {
    const key = fav;
    if (!key) return;
    untrack(() => {
      void favorites.reload();
      favorites.seek(key).catch(() => {}); // not had: none marked, the list as it is
    });
  });
  /** A star taken back under Favorites only takes its row, and the focus on its star, away: the focus goes to the next
   *  favorite's star, else the one before; the last one gone, the filter goes too, and the focus stays on that star. */
  async function unstarred(h: Hl, now?: Hl) {
    if (!favoritesOnly || !now || now.favorite || !doc) return;
    const was = doc.highlights.filter((x) => x.favorite || keyOf(x) === keyOf(h)).findIndex((x) => keyOf(x) === keyOf(h));
    await tick();
    if (document.activeElement && document.activeElement !== document.body) return; // it went elsewhere meanwhile
    const at = onlyStarred ? was : doc.highlights.findIndex((x) => keyOf(x) === keyOf(h));
    const stars = mine?.querySelectorAll<HTMLElement>('.star');
    (stars?.length ? stars[Math.max(0, Math.min(at, stars.length - 1))] : heading)?.focus();
  }

  // The view's keys (lib/keys.ts's Highlights rows), while it's open: the selection is the highlight the focus is
  // in, and moves with it, scrolled into view, stopping at either end. Enter on a passage is its own (HighlightItem).
  let homeLink: HTMLElement | undefined = $state();
  let narrow = $state(false); // the list folded into its strip (ListPane)
  let listOpen = $state(false); // the strip widened, the list over the article
  const covered = $derived(narrow && listOpen); // the article hidden under the list: its keys rest
  const focused = () => [...(mine?.children ?? [])].findIndex((li) => li.contains(document.activeElement));
  function go(by: 1 | -1) {
    const to = mine?.children[stepTo(focused(), hls.length, by)]?.querySelector<HTMLElement>(PASSAGE);
    to?.focus({ preventScroll: true });
    to?.scrollIntoView({ block: 'nearest' });
  }
  /** Its drawer, opened (`on`) or toggled, for the highlight the focus is in; none in a read-only library. */
  function drawer(on?: boolean) {
    const h = hls[focused()];
    if (!h || !writable) return false;
    toggled(h)(on ?? opened !== stateKey(h));
  }
  /** The drawer closed, the focus back on its passage. */
  async function shut() {
    const i = hls.findIndex((h) => stateKey(h) === opened);
    opened = null;
    await tick();
    mine?.children[i]?.querySelector<HTMLElement>(PASSAGE)?.focus();
  }
  $effect(() => {
    if (!atEnd || covered) return;
    return bind({
      selNext: () => go(1),
      selPrev: () => go(-1),
      open: () => drawer(),
      new: () => drawer(true),
      focus: () => void mine?.children[focused()]?.querySelector<HTMLButtonElement>('.star')?.click(),
      // Back where it was opened from (a source's pane: the link that shows; Highlights below the fold), or,
      // with the Reader's list folded into its strip (ListPane, docs/UI.md rule 9), to that list: '#/reader' unpicks it.
      escape: () => (opened ? void shut() : homeLink || narrow ? void (location.hash = home) : false),
    });
  });

  const address = (on: boolean) => {
    history.replaceState(history.state, '', readerHref(openId!, on, cameFrom));
    hash = location.hash;
  };
  function toView(key?: string) {
    if (atEnd || !openId) return;
    const el = document.activeElement;
    from = el instanceof HTMLElement && pane?.contains(el) ? el : null;
    toward = key;
    address(true);
  }
  /** Back to the article; `leaving` to show or edit a passage there. Resolved once the article is the page again. */
  async function fromView(leaving = false) {
    if (!atEnd || book) return; // a book has no article to go back to
    away = leaving;
    address(false);
    await tick();
  }

  // Opened, or another article's: the focus on its title, or on the highlight just edited, without scrolling, once
  // the title is there (opened at its address, the article comes first). Opened again, as it was fading out, it's the
  // same view. Opened over the same article, its highlights are asked again: one made elsewhere since is in it too.
  // Left, the same article still open: its drawer closed, and the article 150 px above its end, the focus back. Left
  // for another (Next, or Archive or Delete opening the next), the focus, lost with the view, goes to the article.
  let landing = false; // opened, its focus not placed yet
  let was = { id: null as string | null, on: false };
  $effect(() => {
    const [id, on] = [openId, atEnd];
    untrack(() => {
      if (on && !(was.on && was.id === id)) {
        landing = true;
        void tick().then(land);
      }
      if (on && !was.on && was.id === id && id) void reading.refresh(id);
      if (!on && was.on && was.id === id) left();
      if (!on && was.on && was.id !== id) void tick().then(rescue);
      was = { id, on };
    });
  });
  $effect(() => void (heading && (doc?.id ?? true) && untrack(land)));
  /** A book's highlight in the address (`?h=`: a task's, a search hit's): the view lands on it, in view, once the
   *  document is here. */
  function land() {
    const aimed = book && target ? target : null;
    if (!landing || !heading || (aimed && !doc)) return;
    landing = false;
    const i = toward ? doc?.highlights.findIndex((x) => stateKey(x) === toward) ?? -1
      : aimed ? doc?.highlights.findIndex((x) => x.id === aimed) ?? -1 : -1;
    toward = undefined;
    const to = mine?.children[i]?.querySelector<HTMLElement>(aimed ? PASSAGE : '.quote');
    (to ?? heading).focus({ preventScroll: true });
    if (to && aimed) to.scrollIntoView({ block: 'center' });
  }
  /** The focus, gone with the view (on its control, or to the page), to the article, where you are now. */
  function rescue() {
    const a = document.activeElement;
    if (!a || a === document.body || a.closest('.end-view')) pane?.focus({ preventScroll: true });
  }
  function left() {
    opened = null;
    if (away) return void (away = false);
    const p = pane;
    if (p) p.scrollTop = p.scrollHeight - p.clientHeight - BACK_PX;
    const to = from?.isConnected ? from : onward;
    from = null;
    void tick().then(() => to?.focus({ preventScroll: true }));
  }

  /** End, or Space at the end of the text (the chevron showing), opens the view, as scrolling there would; not in a
   *  field or on a control, which have their own use for them, nor with a modifier (Shift selects). Whether it did. */
  function endKey(e: KeyboardEvent): boolean {
    if (atEnd || !doc || loading || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || !(e.key === 'End' || (e.key === ' ' && near))) return false;
    const t = e.target instanceof Element ? e.target : null;
    if (t && t !== document.body && (!pane?.contains(t) || t.closest('input, textarea, select, button, a, [contenteditable], [role=button]'))) return false;
    toView();
    return true;
  }
  /** Up at the view's top, but not in a note being written nor while you select text in it (a phone's drag); a
   *  selection left in the article beneath doesn't count. */
  function yours(e: Event) {
    const sel = getSelection();
    const selecting = !!sel && !sel.isCollapsed && !!view?.contains(sel.anchorNode);
    return !(e.target instanceof Element && e.target.closest('textarea, input')) && !selecting;
  }
  /** Up at its top it leaves, and the wheel's own scroll is cancelled: the view, fading out, is inert by then and
   *  the article isn't, so Chrome, hit-testing after this handler, could scroll the article by the wheel's step too,
   *  250 px above its end, not 150. staff-engineer: a trackpad's later wheel events, once the view is inert, go to the
   *  article and scroll it up, as a scroll up should. */
  function onViewWheel(e: WheelEvent) {
    if (e.deltaY >= 0 || e.ctrlKey || !view || view.scrollTop > 0 || !yours(e)) return;
    e.preventDefault();
    void fromView();
  }
  const onViewTouch = (e: TouchEvent) => void (pull = e.touches.length === 1 ? e.touches[0].clientY : null);
  function onViewPull(e: TouchEvent) {
    if (pull === null || !view || view.scrollTop > 0 || e.touches[0].clientY - pull <= PULL_PX || !yours(e)) return;
    pull = null;
    void fromView();
  }
  /** Show in article, Edit passage: the view gives way to the article, at the passage; the focus, gone with Show's
   *  button, on the article (Edit's bar takes it). */
  async function showFrom(h: Hl) {
    await fromView(true);
    reveal(h);
    pane?.focus({ preventScroll: true });
  }
  async function editFrom(h: Hl) {
    await fromView(true);
    if (!edit(h)) toast('loam can’t find this passage in its copy of the article, so it can’t edit it', { tone: 'error' });
  }

  // Your highlights out of review, asked as the view opens: each says so, with Put back.
  let unreviewed = $state<string[]>([]);
  $effect(() => {
    const id = atEnd ? openId : null;
    unreviewed = [];
    if (id) void api.get<{ highlight_ids: string[] }>(`/reading/review/excluded?document_id=${id}`).then((r) => (unreviewed = r.highlight_ids), () => {});
  });
  async function putBack(id: string) {
    try {
      unreviewed = (await api.patch<{ highlight_ids: string[] }>(`/reading/review/${id}`, { excluded: false })).highlight_ids;
      toast('Back in your review');
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t put it back', { tone: 'error' });
    }
  }

  /** Archive, `at` the top or the foot: as a swipe does, with Undo; then the next one opens. Refused, the
   *  focus is back on the Archive that asked, which lost it while disabled. Another article opened meanwhile (the list,
   *  Back) stays: nothing moves the focus or the page. */
  async function archiveOpen(at: Where) {
    if (!doc || busy) return;
    const [id, after] = [doc.id, next];
    busy = 'archive';
    const archived = await archive(doc);
    busy = '';
    if (destroyed || openId !== id) return;
    if (archived) leave(after ? hrefOf(after.id) : home);
    else focusOn(() => archiveButton[at]);
  }

  /** Unarchive, from the top in Archive: back in the Inbox, and you stay; the button is Archive again, and has
   *  the focus back, which it lost while disabled. */
  async function unarchiveOpen() {
    if (!doc || busy) return;
    const id = doc.id;
    busy = 'unarchive';
    if (await unarchive(doc)) toast('Moved to Unread');
    busy = '';
    if (openId === id) focusOn(() => archiveButton.top);
  }

  /** On to another article, or the list, after Archive or Delete: the focus, about to go with the top's button,
   *  on the article, as `rescue` puts it after the foot's (under the view the pane is inert, and this does nothing). */
  function leave(to: string) {
    pane?.focus({ preventScroll: true });
    location.hash = to;
  }

  // --- add to knowledge -------------------------------------------------------------------------------------------

  let knowledge = $state<KnowledgeState | null>(null);
  let whyOpen = $state(false);
  let why = $state('');
  let whyField: HTMLInputElement | undefined = $state();
  let whyArrow: HTMLButtonElement | undefined = $state();
  let addButton: HTMLButtonElement | undefined = $state();
  let undoButton: HTMLButtonElement | undefined = $state();
  /** The control that took over from the one just used, focused: as Delete's question does (`ask`). */
  const focusOn = (el: () => HTMLElement | undefined) => void tick().then(() => el()?.focus({ preventScroll: true }));
  let receipt = $state<Filing[] | null>(null); // what each run that reported it made of it, latest first
  let receiptHeading: HTMLElement | undefined = $state();
  $effect(() => {
    const id = atEnd && !book ? openId : null;
    knowledge = null;
    receipt = null;
    whyOpen = false;
    why = '';
    if (id) void list.knowledgeOf(id).then((k) => { if (openId === id) knowledge = k; }, () => {});
    if (id) void list.receiptOf(id).then((r) => { if (openId === id) receipt = r; }, () => { if (openId === id) receipt = []; });
  });
  // Arrived by See what: once the receipt is asked (there, empty or refused), the address drops `?added`, so Back to the
  // article and a reload are the view's as ever. A receipt there takes the focus, in view, where the title would
  // (`land`), unless you moved it meanwhile.
  $effect(() => {
    if (!toReceipt || (!book && (receipt === null || !doc))) return;
    void tick().then(() => {
      const at = document.activeElement;
      if (receiptHeading && (landing || !at || at === document.body || at === heading)) {
        landing = false;
        receiptHeading.focus({ preventScroll: true });
        receiptHeading.scrollIntoView({ block: 'start' });
      }
      address(true);
    });
  });

  async function openWhy() {
    whyOpen = !whyOpen;
    await tick();
    if (whyOpen) whyField?.focus({ preventScroll: true });
  }

  let setupOpen = $state(false); // the guided setup, over the article
  let setupFrom: HTMLElement | null = null; // what opened it (Add to knowledge, Finish setup): the focus goes back there

  function openSetup(from: HTMLElement | undefined | null) {
    setupFrom = from ?? null;
    setupOpen = true;
  }

  async function addKnowledge(from?: HTMLElement) {
    if (!doc || busy) return;
    if (!knowledge?.available) return openSetup(from ?? addButton);
    busy = 'knowledge';
    const done = await list.addToKnowledge(doc.id, why.trim());
    busy = '';
    if (!done.ok) return void toast(done.message, { tone: 'error' });
    knowledge = done.value;
    whyOpen = false;
    why = '';
    focusOn(() => undoButton ?? addButton);
    if (done.value.state === 'done') toast('Nothing new since the curator took this: add a highlight or a new reason to send it again');
  }

  /** Set up (KnowledgeSetup.svelte): the article as it queued it, back on the article at its Undo. */
  function setUpDone(id: string, k: KnowledgeState | null) {
    setupOpen = false;
    whyOpen = false;
    why = '';
    if (k) {
      knowledge = k;
      list.setUpKnowledge(id, k);
    } else void list.knowledgeOf(id).then((got) => { if (openId === id) knowledge = got; }, () => {});
    focusOn(() => undoButton ?? addButton);
  }

  async function undoKnowledge() {
    if (!doc || busy) return;
    const id = doc.id;
    busy = 'knowledge';
    const done = await list.undoKnowledge(id);
    busy = '';
    if (done.ok) {
      knowledge = done.value;
      focusOn(() => addButton);
    } else {
      toast(done.message, { tone: 'error' });
      void list.knowledgeOf(id).then((k) => { if (openId === id) knowledge = k; }, () => {}); // a run took it meanwhile: say so
    }
  }

  // --- delete the article ---------------------------------------------------------------------------------------

  /** Delete asks first, `at` the top or the foot: the focus goes to Keep, the safe answer, and Esc is Keep too; either
   *  answer puts it back on the Delete that asked. Asked in one place, the other isn't asking. */
  async function ask(at: Where, on: boolean) {
    asking = on ? at : null;
    await tick();
    (on ? keepButton : askButton)[at]?.focus();
  }
  const esc = (at: Where) => (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation(); // Keep, and no more: the view's Esc (a phone's way back) isn't asked
    void ask(at, false);
  };

  /** Deleted, asked `at` the top or the foot: the next article opens, or the list, and a toast says which went.
   *  Refused, the focus is back on Keep there. Another article opened meanwhile stays, as with Archive. */
  async function remove(at: Where) {
    if (!doc || busy) return;
    const [gone, after] = [doc, next];
    busy = 'delete';
    const done = await reading.deleteDoc(gone);
    busy = '';
    if (!done.ok) {
      toast(done.message, { tone: 'error' });
      if (openId === gone.id) focusOn(() => keepButton[at]);
      return;
    }
    const title = gone.title.length > 60 ? `${gone.title.slice(0, 60).trimEnd()}…` : gone.title;
    toast(`Deleted “${title}”`);
    if (fromHl) void byDocument.reload();
    if (destroyed || openId !== gone.id) return;
    asking = null;
    leave(after ? hrefOf(after.id) : goneTo);
  }

  // --- swipe an item left to archive it -----------------------------------------------------------------------

  // On touch, its pointer events; on a trackpad, one gesture's horizontal wheel deltas, which has ended when they stop
  // (the web has no wheel end). The first movement settles the axis: a scroll stays a scroll. The keyboard has Archive.
  const QUIET = 150; // ms without a wheel event: the fingers are off the trackpad, and its momentum spent
  let swipe = $state<{ id: string; offset: number; held: boolean } | null>(null); // the item drawn aside, and by how much
  let gesture: { doc: Doc; width: number; x: number; y: number; dx: number; dy: number; axis: 'x' | 'y' | null } | null = null;
  let quiet: ReturnType<typeof setTimeout> | undefined;

  /** Archiving makes sense for an item that isn't archived yet. */
  const swipeable = (d: Doc) => d.location !== 'archive';

  function begin(d: Doc, el: HTMLElement, x = 0, y = 0) {
    if (swipe && !swipe.held && swipe.offset) return; // one is sliding out while it archives: no other till it's done
    gesture = { doc: d, width: el.offsetWidth, x, y, dx: 0, dy: 0, axis: null };
  }

  function track(dx: number, dy: number) {
    if (!gesture) return;
    Object.assign(gesture, { dx, dy, axis: gesture.axis ?? axisOf(dx, dy) });
    if (gesture.axis === 'x' && swipeable(gesture.doc)) swipe = { id: gesture.doc.id, offset: swiped(dx, gesture.width).offset, held: true };
  }

  /** Let go: past the threshold it slides out and archives, short of it, or read-only, it snaps back. */
  async function release() {
    const g = gesture;
    gesture = null;
    if (g?.axis !== 'x' || !swipeable(g.doc)) return;
    if (!swiped(g.dx, g.width).archives || !writable) return void (swipe = { id: g.doc.id, offset: 0, held: false });
    swipe = { id: g.doc.id, offset: -g.width, held: false };
    await archive(g.doc);
    swipe = { id: g.doc.id, offset: 0, held: false }; // gone from the Inbox; kept in a search, tagged
  }

  function press(e: PointerEvent, d: Doc) {
    if (e.isPrimary && e.pointerType !== 'mouse') begin(d, e.currentTarget as HTMLElement, e.clientX, e.clientY); // a mouse selects and clicks
  }
  const drag = (e: PointerEvent) => { if (e.isPrimary && gesture) track(e.clientX - gesture.x, e.clientY - gesture.y); };
  const lift = (e: PointerEvent) => { if (e.isPrimary) void release(); };
  /** The browser took the touch (a scroll, a long press): the item goes back, nothing archived. */
  function cancel(e: PointerEvent) {
    if (!e.isPrimary) return;
    gesture = null;
    if (swipe?.held) swipe = { ...swipe, offset: 0, held: false };
  }

  function wheel(e: WheelEvent, d: Doc) {
    // A mouse's wheel never swipes: Shift+wheel and a tilt wheel give ~100 px a notch, one notch past 30%. Line deltas
    // are a mouse's; Ctrl is a pinch-zoom. staff-engineer: a Chrome thumb wheel reporting pixels still could; the next
    // step is to ask several wheel events of a gesture, as a trackpad sends and a notch doesn't.
    if (e.shiftKey || e.ctrlKey || e.deltaMode) return;
    if (!gesture) begin(d, e.currentTarget as HTMLElement);
    if (gesture) track(gesture.dx - e.deltaX, gesture.dy - e.deltaY); // fingers left scroll right: deltaX > 0
    // A swipe doesn't scroll the list sideways. It can't stop back either: on a real touchpad Chrome makes the rest of a
    // scroll non-cancelable once its first wheel event wasn't prevented, before the 8 px lock. overscroll-behavior-x does.
    if (gesture?.axis === 'x' && swipeable(gesture.doc)) e.preventDefault();
    clearTimeout(quiet);
    quiet = setTimeout(release, QUIET);
  }

  /** Archive, by a swipe or the article's button: "Archived", with Undo. Whether it was. */
  async function archive(d: Doc): Promise<boolean> {
    const done = await reading.move(d, 'archive');
    if (done.ok && fromHl) void byDocument.reload(); // its tag there
    if (!done.ok) toast(done.message, { tone: 'error' });
    else toast('Archived', { action: { label: 'Undo', run: () => void unarchive(d) } });
    return done.ok;
  }

  /** Undo, and the top's Unarchive: back in the Inbox. Whether it was. */
  async function unarchive(d: Doc): Promise<boolean> {
    const done = await reading.move({ ...d, location: 'archive' }, 'new');
    if (done.ok && byDocument.listing) void byDocument.load();
    if (!done.ok) toast(done.message, { tone: 'error' });
    return done.ok;
  }

  // --- the list ------------------------------------------------------------------------------------------------------

  let typing: ReturnType<typeof setTimeout> | undefined;
  function search() {
    clearTimeout(typing);
    typing = setTimeout(() => { reading.q = q; void reading.load(); }, 250);
  }
  /** The Inbox again, out of a search. Its count is the whole library's. */
  function pick() {
    q = reading.q = '';
    void reading.load();
  }

  function onScroll() {
    if (!pane) return;
    if (linkMenu && pane.scrollTop !== linkMenu.top) closeMenu(); // a scroll's event may come after the click that opened it
    const max = pane.scrollHeight - pane.clientHeight;
    progress = max > 0 ? pane.scrollTop / max : 1;
    const [was, now] = [paneAt, placeOf(pane)];
    paneAt = now;
    if (reachedEnd(was, now, END_PX) && doc && !loading && !guided && !editing) toView();
  }
  function onResize() {
    if (linkMenu) closeMenu();
    if (pane) paneAt = placeOf(pane); // reflowed, and clamped, before its scroll event
  }
</script>

<svelte:document onselectionchange={onSelectionChange} onpointerdown={onPointerDown} onmousedown={onMouseDown} onpointerup={onPointerUp}
  onpointercancel={onPointerUp} />
<svelte:window onkeydown={onKeyDown} onblur={() => (pressed = false)} onresize={onResize} />

{#if sources}
  <ReaderSources {hash} />
{:else}
<!-- A list-and-detail page (docs/UI.md rules 6–10, the Reader): ListPane's list beside the paper, folded below 860 px. -->
<ListPane title={fromHl ? 'Highlights' : 'Reader'} current={openId ?? null} count={fromHl ? highlightsTitle.documents : unread?.n}
  countLabel={fromHl ? highlightsTitle.said : unread?.said} bind:narrow bind:open={listOpen}>
  {#snippet meta()}{fromHl ? highlightsTitle.meta : unread?.said}{/snippet}
  {#snippet column(fold)}
    {#if fromHl}
      <HighlightsList tab={fav ? 'favorites' : 'document'} current={fav ?? openId} onpicked={fold} />
    {:else}
      <div class="tabs">
        <ListTabs label="Reader" tabs={[{ id: 'inbox', label: 'Unread', n: reading.listing?.counts.new, on: !reading.q }, { id: 'sources', label: 'Sources', on: false }]}
          onpick={(id) => (id === 'sources' ? (location.hash = SOURCES) : pick())} />
      </div>
      {#if inboxNote}<p class="notice inbox-note" role="status">{inboxNote}</p>{/if}

      {#if reading.listing && !library}
        {#if inbox}
          <p class="notice">Your library is empty. Each newsletter that reaches the Reader’s mailbox comes in here, and so does each page you save and each feed’s posts: add them in <a href={SOURCES}>Sources</a>.</p>
        {:else}
          <p class="notice">Your library is empty. Save a page, follow a feed or get a newsletter in <a href={SOURCES}>Sources</a>.</p>
        {/if}
      {:else}
        <div class="tools">
          <input class="input" type="search" bind:value={q} oninput={search} placeholder="Find by title, author or site" aria-label="Find in your library" />
          {#if feeds.length}
            <select class="input" value={feedFilter ?? ''} onchange={(e) => pickFeed(e.currentTarget.value)} aria-label="Show one feed’s documents">
              <option value="">All documents</option>
              {#each feeds as f (f.id)}<option value={f.id}>From {f.name}</option>{/each}
            </select>
          {/if}
        </div>

        <!-- Also over a list: a failed search or reload leaves the one before, with no Show more. -->
        {#if reading.failed}<p class="muted">Couldn’t load your library. <button class="link" onclick={() => reading.reload()}>Try again</button></p>{/if}
        {#if !reading.listing}
          {#if !reading.failed}<p class="muted">Loading…</p>{/if}
        {:else if !reading.docs.length}
          <p class="muted">{reading.q ? 'Nothing matches.' : reading.feed ? 'Nothing from this feed here.' : 'Nothing unread.'}</p>
        {:else}
          <ul class="docs">
            {#each reading.docs as d (d.id)}
              <li>
                {#if swipe?.id === d.id}
                  <span class="reveal" class:no={!writable} class:held={swipe.held} style:width="{-swipe.offset}px" aria-hidden="true"><span>{writable ? 'Archive' : 'Read-only'}</span></span>
                {/if}
                <DocItem {d} href="#/reader/{d.id}" on={d.id === openId} feed={feedName(d)} held={swipe?.id === d.id && swipe.held}
                  offset={swipe?.id === d.id ? swipe.offset : 0}
                  onpointerdown={(e) => press(e, d)} onpointermove={drag} onpointerup={lift} onpointercancel={cancel} onwheel={(e) => wheel(e, d)} />
                <!-- What the curator made of it, once it isn't queued: a link of its own under the row, as a link can't sit in one. -->
                {#if !d.knowledge && d.knowledge_added}
                  <a class="added" href="#/reader/{d.id}/highlights?added" style:translate={swipe?.id === d.id && swipe.offset ? `${swipe.offset}px` : undefined}>
                    {addedLabel(d.knowledge_added)}{' · '}<span class="see">See what</span></a>
                {/if}
              </li>
            {/each}
          </ul>
          {#if reading.more}<button class="btn quiet more" onclick={() => reading.loadMore().catch(() => toast('Couldn’t load more', { tone: 'error' }))}>Show more</button>{/if}
        {/if}
      {/if}
    {/if}
  {/snippet}

  {#snippet detail()}
  <section class="pane" aria-label="Article">
    <!-- The way back to where it was opened from: a source's pane, as the list beside the paper doesn't lead there.
         Highlights' list and the Reader's have none: their strip opens them (docs/UI.md rule 9), and Esc goes back. -->
    {#if fromPane}
      <a class="back" href={home} bind:this={homeLink} aria-keyshortcuts={atEnd ? 'Escape' : undefined}
        title={atEnd ? `Back to ${homeName} (Esc)` : undefined}>‹ {homeName}</a>
    {/if}
    <div class="bar" style:width="{progress * 100}%" aria-hidden="true"></div>
    <div class="scroll" class:away={atEnd} bind:this={pane} onscroll={onScroll} inert={atEnd} tabindex="-1">
      {#if !shown}
        <p class="pick">{list.docs.length ? 'Pick something to read.' : ''}</p>
      {:else if !book}
        {#key shown.id}
          <article bind:this={article}>
            <h1>{shown.title}</h1>
            <p class="meta">
              <!-- The byline's last part (the site, or the author when no site is said) links to the original article, when there is one. -->
              {#each where as part, i}{i ? ' · ' : ''}{#if i === where.length - 1 && shown.url}<a href={shown.url} target="_blank" rel="noopener noreferrer" title="The original article">{part}</a>{:else}{part}{/if}{/each}{#if shown.reading_minutes}{where.length ? ' · ' : ''}{shown.reading_minutes} min{/if}
              <!-- Share, Archive and Delete, on a line of their own when narrow. Archive and Unarchive are one
                   button, which turns into the other. -->
              {#if doc}
                <span class="acts"><span class="sep">· </span>{#if tops && asking === 'top'}
                  <span class="asked" role="group" aria-label="Delete this article?" aria-describedby="delete-why-top">Delete this article?
                    <span id="delete-why-top">Its highlights and notes go too.</span> ·
                    <span class="answers-top"><button class="text-button danger" onclick={() => remove('top')} onkeydown={esc('top')} disabled={!!busy}>{busy === 'delete' ? 'Deleting…' : 'Delete'}</button> ·
                    <button class="text-button" bind:this={keepButton.top} onclick={() => ask('top', false)} onkeydown={esc('top')} disabled={!!busy}>Keep</button></span></span>
                {:else}
                  <ShareLink doc={shown.id} />{#if tops}{@const archived = doc.location === 'archive'} ·
                    <button class="text-button" bind:this={archiveButton.top} onclick={archived ? unarchiveOpen : () => archiveOpen('top')} disabled={!!busy}
                      aria-label={busy ? undefined : archived ? 'Unarchive: move to Unread' : 'Archive this article'}>{busy === 'archive' ? 'Archiving…' : busy === 'unarchive' ? 'Moving…' : archived ? 'Unarchive' : 'Archive'}</button> ·
                    <button class="text-button" bind:this={askButton.top} onclick={() => ask('top', true)} disabled={!!busy} aria-label="Delete this article">Delete</button>
                  {/if}
                {/if}</span>
              {/if}
            </p>
            {#if !doc || (loading && doc.html === undefined)}
              <p class="muted wait">Loading…</p>
            {:else if doc.text_error}
              <p class="notice">There’s no text loam can show for this one.</p>
            {:else if !html}
              <p class="notice">There’s no text loam can show for this one (a PDF, a video?).</p>
            {:else}
              <!-- A link's own Enter is a click: the keyboard opens its menu too. -->
              <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
              <div class="body" bind:this={body} onclick={onArticleClick}>{@html html}</div>
              {#if edges}
                <span class="edge-mark edge-start" style:left="{edges.start.x}px" style:top="{edges.start.y}px" style:height="{edges.start.h}px" aria-hidden="true"></span>
                <span class="edge-mark edge-end" style:left="{edges.end.x}px" style:top="{edges.end.y}px" style:height="{edges.end.h}px" aria-hidden="true"></span>
              {/if}
            {/if}
            {#if doc && !loading}
              <button class="onward" class:near bind:this={onward} onclick={() => toView()} aria-label="Highlights"><Icon name="caret" size={28} /></button>
            {/if}
          </article>
        {/key}
      {/if}
    </div>

    <!-- One report on the article: what came of it, its notes with what each run did and its sentence, and the question
         it left you. -->
    {#snippet filed(f: Filing)}
      <p class="r-when">{outcomeLabel(f)} · {f.agent ?? 'the curator'} · {ago(f.at)}</p>
      {#if f.notes.length}
        <ul class="r-notes">
          {#each f.notes as n (`${n.vault_id}:${n.path}`)}
            <li><a href={noteHref(n.vault_id, n.path)}>{n.title}</a> <span class="r-kind">{madeLabel(n)}</span>{#if n.changed}<span class="r-changed">{n.changed}</span>{/if}</li>
          {/each}
        </ul>
      {/if}
      {#if f.outcome === 'review'}<p class="r-needs">{f.reason} <a href={needsHref(f.source.vault_id)}>Resolve it in Notes</a></p>{/if}
    {/snippet}
    {#if atEnd && shown}
      <section class="end-view" bind:this={view} aria-labelledby="end-title" onwheel={onViewWheel} ontouchstart={onViewTouch} ontouchmove={onViewPull}
        transition:fade={{ duration: reduced ? 0 : FADE_MS, easing: cubicInOut }}>
        <div class="leaf">
          {#if !book}<button class="return" onclick={() => fromView()}><Icon name="caret" size={16} />Back to the article</button>{/if}
          <p class="label">Highlights</p>
          <h2 id="end-title" tabindex="-1" bind:this={heading}>{shown.title}</h2>
          {#if !doc}
            <p class="muted wait">Loading…</p>
          {:else}
            {#if doc.highlights.some((h) => h.favorite)}
              <button class="only" aria-pressed={onlyStarred} onclick={() => (favoritesOnly = !favoritesOnly)}><Icon name={onlyStarred ? 'starred' : 'star'} size={16} />Favorites only</button>
            {/if}
            <!-- The list stays when its last highlight goes, so the focus has somewhere to go (HighlightItem's remove). -->
            <ul class="hls" tabindex="-1" aria-label="Your highlights" bind:this={mine}>
              {#each hls as h (keyOf(h))}
                <HighlightItem {h} {doc} open={opened === stateKey(h)} {writable} unplaced={!!html && unplaced[keyOf(h)]}
                  ontoggle={toggled(h)} onshow={html && !unplaced[keyOf(h)] ? () => showFrom(h) : undefined}
                  onedit={html && !unplaced[keyOf(h)] ? () => editFrom(h) : undefined}
                  onputback={h.id && unreviewed.includes(h.id) ? () => putBack(h.id!) : undefined} onchange={(now) => { if (fav) void favorites.reload(); return unstarred(h, now); }} />
              {:else}<li class="empty">Nothing highlighted yet.</li>
              {/each}
            </ul>

            {#if receipt?.length}
              {@const earlier = receipt.slice(1)}
              <section class="receipt" aria-labelledby="receipt-h">
                <h3 id="receipt-h" tabindex="-1" bind:this={receiptHeading}>What this article added</h3>
                {@render filed(receipt[0])}
                {#if earlier.length}
                  <details class="r-earlier">
                    <summary>{earlier.length === 1 ? 'An earlier filing' : `${earlier.length} earlier filings`}</summary>
                    {#each earlier as f (f.id)}<div class="r-filing">{@render filed(f)}</div>{/each}
                  </details>
                {/if}
              </section>
            {/if}

            <div class="done" role="group" aria-label="This article">
              {#if doc.location !== 'archive'}
                <button class="btn" bind:this={archiveButton.foot} onclick={() => archiveOpen('foot')} disabled={!writable || !!busy} aria-describedby={readOnly ? 'archive-why' : undefined}>
                  {busy === 'archive' ? 'Archiving…' : 'Archive'}
                </button>
              {/if}
              {#if !book && knowledge && (knowledge.agents_exist || knowledge.state !== 'none')}
                <span class="kn" role="group" aria-label="Add to knowledge">
                  {#if knowledge.state === 'waiting'}
                    <span class="kn-state" role="status">{knowledge.available ? 'Queued for tonight' : 'Queued, waiting for the setup'}</span>
                    {#if !knowledge.available && knowledge.agents_exist}<button class="btn" onclick={(e) => openSetup(e.currentTarget)} disabled={!!busy}>Finish setup</button>{/if}
                    <button class="btn quiet" bind:this={undoButton} onclick={undoKnowledge} disabled={!!busy}>Undo</button>
                  {:else if knowledge.state === 'working'}
                    <span class="kn-state" role="status">Curator working</span>
                  {:else}
                    <button class="btn" bind:this={addButton} onclick={() => addKnowledge(addButton)} disabled={!!busy}>{busy === 'knowledge' ? 'Adding…' : 'Add to knowledge'}</button>
                    <button class="btn kn-arrow" bind:this={whyArrow} aria-expanded={whyOpen} aria-label="Why it matters" title="Why it matters" onclick={openWhy} disabled={!!busy}><Icon name="caret" size={14} /></button>
                  {/if}
                </span>
              {/if}
              {#if writable && asking === 'foot'}
                {@const question = book ? `Delete this ${kindOf(doc) === 'podcast' ? 'episode' : 'book'}?` : 'Delete this article?'}
                <span class="confirm" role="group" aria-label={question} aria-describedby="delete-why-foot">
                  <span class="ask">{question} <span id="delete-why-foot">Its highlights and notes go too.</span></span>
                  <span class="answers">
                    <button class="btn danger" onclick={() => remove('foot')} onkeydown={esc('foot')} disabled={!!busy}>{busy === 'delete' ? 'Deleting…' : 'Delete'}</button>
                    <button class="btn quiet" bind:this={keepButton.foot} onclick={() => ask('foot', false)} onkeydown={esc('foot')} disabled={!!busy}>Keep</button>
                  </span>
                </span>
              {:else}
                {#if writable}<button class="btn quiet delete" bind:this={askButton.foot} onclick={() => ask('foot', true)} disabled={!!busy}>Delete</button>{/if}
                {#if !book}<ShareLink doc={doc.id} />{/if}
                {#if next}<a class="next" href={hrefOf(next.id)}><span class="to">Next: {next.title}</span><span aria-hidden="true">›</span></a>{/if}
              {/if}
              {#if readOnly && doc.location !== 'archive'}<span id="archive-why" class="why">This library is read-only in loam</span>{/if}
              {#if whyOpen && knowledge && knowledge.state !== 'waiting' && knowledge.state !== 'working'}
                <form class="kn-why" aria-label="Why it matters" onsubmit={(e) => { e.preventDefault(); void addKnowledge(whyArrow); }}>
                  <label class="kn-label" for="kn-reason">Why it matters</label>
                  <input id="kn-reason" class="input" bind:this={whyField} bind:value={why} maxlength={REASON_MAX} autocomplete="off"
                    placeholder="In a few words, if you want to" onkeydown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); whyOpen = false; focusOn(() => whyArrow); } }} />
                  <p class="kn-lead">{leadLine(doc.highlights.length)}</p>
                  <button class="btn" disabled={!!busy}>Add to knowledge</button>
                </form>
              {/if}
            </div>
          {/if}
        </div>
      </section>
    {/if}
    {#if setupOpen && doc}
      <KnowledgeSetup docId={doc.id} reason={why.trim()} onclose={() => { setupOpen = false; focusOn(() => (setupFrom?.isConnected ? setupFrom : addButton) ?? undefined); }}
        ondone={(k) => setUpDone(doc!.id, k)} />
    {/if}
    {#if editing && doc && editing.doc === doc.id}
      <div class="editbar ink" bind:this={bar} role="group" aria-label="Edit the passage">
        <p class="what">Editing the passage<span class="sr" aria-live="polite">{said}</span></p>
        {#each [['start', 'Start'], ['end', 'End']] as const as [edge, name] (edge)}
          <div class="nudges at-{edge}" role="group" aria-label={name}>
            <span class="name" aria-hidden="true">{name}</span>
            <button class="nudge earlier" onclick={() => shift(edge, -1)} aria-label="{name} a word earlier"><Icon name="caret" size={18} /></button>
            <button class="nudge" onclick={() => shift(edge, 1)} aria-label="{name} a word later"><Icon name="caret" size={18} /></button>
          </div>
        {/each}
        <div class="row">
          <button class="btn quiet" onclick={() => done()}>Cancel</button>
          <button class="btn save" onclick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        </div>
      </div>
    {/if}
    {#if linkMenu}
      <InkMenu label={linkMenu.href} x={linkMenu.x} y={linkMenu.y} bind:el={menu} onclose={closeMenu}>
        <span class="where" aria-hidden="true">{linkMenu.href}</span>
        <button role="menuitem" tabindex="-1" onclick={() => saveLink(linkMenu!.href)}>Save to loam</button>
        <a role="menuitem" tabindex="-1" href={linkMenu.href} target="_blank" rel="noopener noreferrer" onclick={() => closeMenu(true)}>Open in browser</a>
      </InkMenu>
    {/if}
  </section>
  {/snippet}
</ListPane>
{/if}
<!-- The Reader's overlay (docs/UI.md rule 16), on both its tabs: + offers the Sources tab's add choices; Check mail below
     it on the Unread tab, when the Reader has its mailbox. A document opened from Highlights is Highlights', which has none. -->
<!-- None while a passage is being edited: its bar's Save sits in that corner on a phone, and the overlay offers nothing then. -->
{#if !fromHl && !editing}
  <ActionOverlay label="Quick actions" create={{ label: 'Add', choices: addChoices }} tools={mailTools} />
{/if}

<style>
  /* The frame is ListPane's (docs/UI.md rules 8, 9): the list's column, its fold into a strip, its title. */
  .inbox-note { margin-bottom: var(--s3); }
  .tools { display: grid; gap: var(--s2); margin-bottom: var(--s3); }
  .tools .input { width: 100%; }
  .tabs { margin-bottom: var(--s3); }
  ul { list-style: none; margin: 0; padding: 0; }
  ul.docs { display: grid; gap: 2px; margin: 0 calc(-1 * var(--s2)); }
  /* A swipe: the item (DocItem) follows the finger, held, and slides out or back once let go (at once with
     reduced motion, app.css). "Archive" shows in the room it leaves. */
  .reveal.held { transition: none; }
  ul.docs > li { position: relative; }
  .reveal { position: absolute; top: 0; right: 0; bottom: 0; display: flex; align-items: center; justify-content: flex-end; overflow: hidden;
    border-radius: var(--radius); background: var(--accent); color: var(--accent-ink); font-size: var(--fs-sm); font-weight: 600;
    white-space: nowrap; transition: width 200ms var(--ease); }
  .reveal span { padding: 0 var(--s3); } /* inside, so at no width the reveal has none */
  .reveal.no { background: var(--line); color: var(--ink-2); }
  .more { margin: var(--s3) 0 0; }
  /* A row's What it added: its own line under the row's meta line, as quiet, with See what as its link. */
  .added { display: block; margin-top: -2px; padding: 0 var(--s2) var(--s2); border-radius: var(--radius); font-size: var(--fs-sm); color: var(--ink-3);
    text-decoration: none; transition: translate 200ms var(--ease); }
  .added .see { color: var(--accent); text-decoration: underline; text-underline-offset: 2px; }
  .added:hover .see { color: var(--ink); }
  .notice { font-size: var(--fs-sm); }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; }

  /* The page, as in the focused-reader mockup: warm paper, and text that dissolves into it at the top and bottom
     edges, 100 px each, as it scrolls. Its own labels are in DM Sans: --font is that face in here, so each label that
     asks for it (the meta line, the buttons, HighlightItem's, ShareLink's) has it; the rest of loam keeps the system's. */
  .pane { --font: var(--sans); position: relative; flex: 1; min-width: 0; display: flex; background: var(--paper); color: var(--paper-ink);
    font-family: var(--sans); container-type: inline-size; } /* sized for the passage-editing bar's @container below */
  .pane :global(::selection) { background: var(--paper-select); }
  .bar { position: absolute; top: 0; left: 0; height: 3px; background: var(--paper-progress); z-index: 2; transition: width 100ms linear; }
  .scroll { flex: 1; overflow: auto; mask-image: linear-gradient(transparent, #000 100px, #000 calc(100% - 100px), transparent);
    transition: opacity 700ms cubic-bezier(0.65, 0, 0.35, 1); } /* the view's fade, svelte/easing's cubicInOut */
  /* Focused in code only, where a control that went had the focus (the highlights view's): the keys scroll the article
     from there, with no ring round the whole page. */
  .scroll:focus { outline: none; }
  /* Sizes and padding are the reading tokens in app.css: a 700 px column, open lines (1.8), justified, its top
     clear of the 100 px fade so a title at rest is never faded. */
  .pick { margin: 30vh auto 0; text-align: center; font: italic 400 var(--read-fs) / 1.6 var(--serif); color: var(--paper-muted); }
  /* At least a screen and 300 px tall, so a short article still scrolls to its end, and its highlights. */
  article { max-width: 700px; min-height: calc(100% + 300px); margin: 0 auto; padding: var(--read-pad); padding-top: 100px;
    font: 400 var(--read-fs) / 1.8 var(--serif); letter-spacing: -0.01em; }
  article h1 { margin: 0 0 0.3em; font-size: var(--read-h1); font-weight: 500; line-height: 1.2; letter-spacing: -0.015em; text-wrap: balance; }
  .meta { margin: 0 0 2.5em; font: 400 var(--fs-md) / 1.4 var(--font); color: var(--paper-muted); }
  /* Share, Archive and Delete: quiet text, as Share is (ShareLink's .share), in the byline's line; a pane too
     narrow for both puts them on a line of their own under it, without the dot that joined them.
     staff-engineer: wider, they stay inline, so Share's link box sizes against the line as before; a byline long enough
     to fill a wide pane can wrap between them. The upgrade, if one does: keep each "·" with the word after it. */
  /* Each is app.css's .text-button, its look unchanged, its hit area 10 px more above and below and 2 px more each side,
     so a finger finds it: about 38 px tall. Neighbours' areas stay apart: the " · " between them is wider than 4 px.
     Delete and Keep stay on one line, and narrow, the line sits 12 px under the byline, clear of its link. */
  .acts :global(.text-button) { position: relative; }
  .acts :global(.text-button::after) { content: ''; position: absolute; inset: -10px -2px; }
  .acts .danger { color: var(--danger); }
  .asked { color: var(--paper-ink); }
  .answers-top { white-space: nowrap; }
  @container (max-width: 520px) {
    .acts { display: block; margin-top: var(--s3); }
    .sep { display: none; }
  }
  /* Links in the pane are ink with a thin rule under them: gold is for your reading only. */
  .meta a, .notice a, .body :global(a) { color: var(--paper-ink); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
  .meta a:hover, .notice a:hover, .body :global(a:hover) { text-decoration-color: currentColor; }
  .wait { font: italic 400 var(--fs-md) / 1.4 var(--font); }
  /* One gap between the text's blocks, the mockup's 1.5em; a heading has more above it than that, and sits close
     to what it heads. */
  .body :global(p) { margin: 0 0 1.5em; text-align: justify; hyphens: auto; }
  .body :global(:is(h1, h2, h3, h4, h5, h6)) { margin: 2em 0 0.6em; font-weight: 600; line-height: 1.3; letter-spacing: -0.01em; }
  .body :global(:is(h1, h2)) { font-size: var(--read-h2); }
  .body :global(:is(h3, h4, h5, h6)) { font-size: var(--read-h3); }
  .body :global(:is(ul, ol)) { margin: 0 0 1.5em; padding-left: 1.4em; list-style: revert; }
  .body :global(li) { margin: 0 0 0.4em; }
  .body :global(li > p:last-child) { margin-bottom: 0; } /* an item set in a paragraph keeps the item's gap, not a block's */
  .body :global(blockquote) { margin: 0 0 1.5em; padding-left: 1em; border-left: 3px solid var(--paper-line); color: var(--paper-muted); font-style: italic; }
  .body :global(pre) { overflow-x: auto; margin: 0 0 1.5em; padding: 0.8em; border-radius: var(--radius); background: var(--paper-line); font: 400 var(--read-sm) / 1.5 var(--mono); }
  .body :global(code) { font: 400 var(--read-sm) var(--mono); }
  .body :global(pre code) { font-size: inherit; } /* pre already has --read-sm: an em twice would shrink it twice */
  .body :global(hr) { border: 0; border-top: 1px solid var(--paper-line); margin: 2em 0; }
  .body :global(table) { border-collapse: collapse; margin: 0 0 1.5em; font-size: var(--read-sm); display: block; overflow-x: auto; }
  .body :global(:is(td, th)) { border: 1px solid var(--paper-line); padding: 0.3em 0.6em; vertical-align: top; }
  /* A mail's layout table (article.ts's markLayout) reads as the text it holds: its rows and cells one under the
     other, no grid, no padding, nothing to scroll sideways, a long word broken rather than the page widened. These
     reach its own cells only (child combinators): a data table inside one keeps its grid. */
  .body :global(table[data-layout]) { margin: 0; font-size: inherit; overflow: visible; overflow-wrap: break-word; }
  .body :global(table[data-layout] > :is(thead, tbody, tfoot)),
  .body :global(table[data-layout] > :is(thead, tbody, tfoot) > tr) { display: block; }
  .body :global(table[data-layout] > :is(thead, tbody, tfoot) > tr > :is(td, th)) { display: block; border: 0; padding: 0; text-align: inherit; font-weight: inherit; }
  .body :global(figcaption) { font-size: var(--read-sm); color: var(--paper-muted); }
  .body :global(img) { display: block; max-width: 100%; height: auto; margin: 0 auto 1.5em; border-radius: var(--radius); }
  .body :global(img[hidden]) { display: none; }
  .body :global(figure) { margin: 0 0 1.5em; }
  .body :global(figure img) { margin-bottom: 0.4em; }
  /* Near the end, a chevron that bobs gently below the text, fading in: the Highlights button. Reduced motion:
     still, and at once (app.css). */
  .onward { display: flex; justify-content: center; width: 44px; height: 44px; margin: 1em auto 0; padding: 0; align-items: center;
    border: 0; border-radius: 50%; background: none; color: var(--paper-muted); opacity: 0; transition: opacity 500ms var(--ease); }
  .onward.near, .onward:focus-visible { opacity: 1; }
  .onward:hover { color: var(--paper-ink); }
  .onward :global(svg) { rotate: 90deg; animation: bob 2.4s ease-in-out infinite; }
  @keyframes bob { 50% { translate: 0 5px; } }
  @media (prefers-reduced-motion: reduce) { .onward :global(svg) { animation: none; } }

  /* The highlights view: a leaf after the text, over the article as it fades, its column where the article's
     is, so only the words change. The eyebrow and the title, then your highlights, then the row for when you're done.
     Its own scroll: a pull at its top is the way back, never the browser's refresh, not even while it's too short to
     scroll, when its own overscroll-behavior has nothing to contain: the page's is off while the view is there. */
  .scroll.away { opacity: 0; }
  .end-view { position: absolute; inset: 0; z-index: 2; overflow-y: auto; overscroll-behavior: contain; background: var(--paper); }
  :global(:root:has(.end-view)) { overscroll-behavior-y: none; }
  .leaf { max-width: 700px; margin: 0 auto; padding: var(--read-pad); padding-top: 72px; font: 400 var(--read-fs) / 1.8 var(--serif); letter-spacing: -0.01em; }
  .return { display: inline-flex; align-items: center; gap: var(--s1); height: 32px; margin: 0 0 var(--s6) calc(-1 * var(--s1)); padding: 0 var(--s2) 0 var(--s1);
    border: 0; border-radius: var(--radius); background: none; color: var(--paper-muted); font: 500 var(--fs-sm) / 1 var(--font); letter-spacing: 0; }
  .return:hover { background: var(--hover); color: var(--paper-ink); }
  .return :global(svg) { rotate: -90deg; }
  .label { margin: 0 0 var(--s3); font: 600 var(--fs-xs) / 1 var(--font); letter-spacing: 0.12em; text-transform: uppercase; color: var(--paper-muted); }
  .end-view h2 { margin: 0 0 1.6em; font-size: var(--read-h2); font-weight: 500; line-height: 1.25; letter-spacing: -0.015em; text-wrap: balance; }
  .end-view h2:focus { outline: none; } /* focused in code, as the view opens: where you are, not a control */
  /* Favorites only: a quiet toggle above the list, as Back to the article is; on, in the star's gold. */
  .only { display: inline-flex; align-items: center; gap: var(--s1); height: 32px; margin: calc(-1 * var(--s4)) 0 var(--s4) calc(-1 * var(--s1));
    padding: 0 var(--s2) 0 var(--s1); border: 0; border-radius: var(--radius); background: none; color: var(--paper-muted);
    font: 500 var(--fs-sm) / 1 var(--font); letter-spacing: 0; }
  .only:hover { background: var(--hover); color: var(--paper-ink); }
  .only[aria-pressed='true'] { color: var(--paper-ink); }
  .only[aria-pressed='true'] :global(svg) { color: var(--paper-accent); }
  .empty { font-style: italic; color: var(--paper-muted); }
  .hls { display: grid; gap: 1.5em; }
  .hls:focus { outline: none; } /* focused only in code, when its last highlight was deleted: nothing to point at */
  /* Its foot, where you finish: Archive, the one bordered button, then Delete and Share as quiet ones of its height,
     Delete in the danger colour; Next at the far end, its title cut short rather than wrapped. Asked, the row is
     the question and its two answers; it takes a line of its own when Archive leaves it none, as on a phone. */
  .done { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); margin-top: 3em; padding-top: var(--s5); border-top: 1px solid var(--paper-line);
    font: 500 var(--fs-sm) / 1 var(--font); letter-spacing: 0; }
  .done .btn { font: inherit; }
  .done .btn.quiet { color: var(--ink-2); }
  .done .delete, .done .delete:hover { color: var(--danger); }
  .done :global(.share) { height: 32px; padding: 0 var(--s3); border-radius: var(--radius); font-weight: 500; }
  .done :global(.share:hover) { background: var(--hover); color: var(--ink); text-decoration: none; }
  /* What this article added: under the highlights, set as the view's labels are; each note's title a link in ink,
     what the run did quiet beside it, its sentence under it. A long title or sentence wraps rather than widen the page. */
  .receipt { margin-top: 3em; padding-top: var(--s5); border-top: 1px solid var(--paper-line); font: 400 var(--fs-md) / 1.5 var(--font); letter-spacing: 0; overflow-wrap: anywhere; }
  .receipt h3 { margin: 0 0 var(--s2); font: 600 var(--fs-xs) / 1 var(--font); letter-spacing: 0.12em; text-transform: uppercase; color: var(--paper-muted); }
  .receipt h3:focus { outline: none; } /* focused in code, arrived by See what: where you are, not a control */
  .receipt a { color: var(--paper-ink); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
  .receipt a:hover { text-decoration-color: currentColor; }
  .r-when { margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--paper-muted); }
  .r-notes { display: grid; gap: var(--s3); }
  .r-kind { margin-left: var(--s1); font-size: var(--fs-sm); color: var(--paper-muted); }
  .r-changed { display: block; color: var(--paper-ink); }
  .r-needs { margin: var(--s3) 0 0; padding-left: var(--s3); border-left: 2px solid var(--warn); }
  .r-earlier { margin-top: var(--s4); }
  .r-earlier summary { cursor: pointer; font-size: var(--fs-sm); color: var(--paper-muted); }
  .r-filing { margin-top: var(--s3); padding-top: var(--s3); border-top: 1px solid var(--paper-line); }
  /* Add to knowledge: the button and its arrow, side by side; its "Why it matters" on a line of its own. */
  .kn { display: inline-flex; align-items: center; gap: var(--s1); }
  .kn-state { color: var(--paper-muted); }
  .kn-arrow { width: 32px; padding: 0; justify-content: center; }
  .kn-arrow :global(svg) { rotate: 90deg; transition: rotate 150ms var(--ease); }
  .kn-arrow[aria-expanded='true'] :global(svg) { rotate: -90deg; }
  .kn-why { flex-basis: 100%; display: grid; gap: var(--s2); margin-top: var(--s2); font: 400 var(--fs-sm) / 1.4 var(--font); color: var(--paper-ink); }
  .kn-why .input { width: 100%; min-width: 0; }
  .kn-why .btn { justify-self: start; }
  .kn-label { font-weight: 500; }
  .kn-lead { margin: 0; color: var(--paper-muted); }
  .confirm { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2) var(--s3); margin-left: var(--s2); }
  .ask { font-weight: 400; line-height: 1.4; color: var(--paper-ink); }
  .answers { display: flex; gap: var(--s1); }
  .why { font: 400 var(--fs-sm) / 1.4 var(--font); color: var(--paper-muted); }
  .next { display: flex; gap: var(--s1); min-width: 0; max-width: 100%; margin-left: auto; color: var(--ink-2); font: 600 var(--fs-md) / 1.4 var(--font); text-decoration: none; }
  .next .to { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .next:hover .to { text-decoration: underline; text-underline-offset: 3px; }
  .back { display: block; position: absolute; top: var(--s2); left: var(--s2); z-index: 3; height: 32px; line-height: 32px; padding: 0 var(--s3); border-radius: 16px; background: var(--paper); color: var(--paper-ink); font-weight: 600; text-decoration: none;
    max-width: calc(100% - 2 * var(--s2)); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } /* a source's name can be long */
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

  /* Editing a passage. In the text, the passage stays your highlight, its two edges bracketed in the gold, ⌜ and
     ⌟, as a proofreader marks a passage. At the foot of the pane, the app's bar for a mode (SelectionBar's ink): its
     Start and End wear the same brackets, so each pair of ‹ › says which edge it moves. */
  :global(::highlight(reader-edit)) { background-color: var(--paper-mark); text-decoration: underline 2px var(--paper-accent); }
  article { position: relative; } /* where the brackets are placed from */
  .edge-mark { position: absolute; width: 7px; border: 0 solid var(--paper-accent); pointer-events: none; scroll-margin: 96px 0 160px;
    transition: left 120ms var(--ease), top 120ms var(--ease), height 120ms var(--ease); }
  .edge-start { translate: -4px 0; border-width: 2px 0 0 2px; }
  .edge-end { translate: -3px 0; border-width: 0 2px 2px 0; }
  /* The bar: app.css's ink, shared with a link's menu (InkMenu); each places and lays out its own. */
  .editbar { position: absolute; z-index: 3; left: 50%; bottom: var(--s5); translate: -50% 0; display: flex; align-items: center; gap: var(--s4);
    padding: var(--s1) var(--s1) var(--s1) var(--s4); white-space: nowrap; }
  .what { margin: 0 var(--s2) 0 0; font-weight: 600; }
  .nudges { display: flex; align-items: center; gap: 2px; }
  .nudges .name { display: inline-flex; align-items: center; gap: 5px; margin-right: var(--s1); opacity: 0.75; }
  .at-start .name::before, .at-end .name::after { content: ""; width: 5px; height: 11px; border: 0 solid currentColor; }
  .at-start .name::before { border-width: 1.5px 0 0 1.5px; }
  .at-end .name::after { border-width: 0 1.5px 1.5px 0; }
  .nudge { display: grid; place-items: center; width: 30px; height: 30px; padding: 0; border: 0; border-radius: 6px; background: none; color: inherit; }
  .nudge:hover { background: rgb(127 127 127 / 0.25); }
  .earlier :global(svg) { rotate: 180deg; }
  .editbar .row { display: flex; gap: 2px; margin-left: var(--s2); }
  .editbar .btn { height: 30px; border: 0; border-radius: 6px; font: 500 var(--fs-sm) / 1 var(--font); letter-spacing: 0; }
  .editbar .btn.quiet { color: inherit; opacity: 0.75; }
  .editbar .btn.quiet:hover { background: rgb(127 127 127 / 0.25); opacity: 1; }
  .editbar .save, .editbar .save:hover { background: var(--bg); color: var(--ink); }
  .editbar .save:hover:not(:disabled) { opacity: 0.9; }
  /* A link's menu (InkMenu: under the link; on a phone the sheet at the pane's foot): its address, quiet. */
  .where { padding: var(--s1) var(--s2) var(--s2); opacity: 0.75; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  /* A pane too narrow for one row (a phone, a small window): the full width in two rows, Start on the left and End on
     the right, as in the text. On a phone its ‹ › and buttons are a finger's size. */
  @container (max-width: 600px) {
    .editbar { left: var(--s2); right: var(--s2); bottom: var(--s2); translate: none; display: grid; grid-template-columns: 1fr auto;
      grid-template-areas: "start end" "what row"; gap: var(--s2) var(--s3); padding: var(--s2) var(--s2) var(--s2) var(--s3); }
    .at-start { grid-area: start; }
    .at-end { grid-area: end; }
    .what { grid-area: what; }
    .editbar .row { grid-area: row; margin: 0; }
  }
  @media (max-width: 760px) {
    .nudge { width: 44px; height: 40px; }
    .editbar .btn { height: 40px; padding: 0 var(--s4); }
    .done .btn, .done :global(.share), .return, .only { height: 40px; }
    .kn-arrow { width: 40px; }
    .confirm { margin-left: 0; }
  }

</style>
