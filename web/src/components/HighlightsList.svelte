<script lang="ts">
  // Highlights' list, beside the paper: its tabs, Documents, Review, Favorites and Sources, then the documents
  // that have highlights, Archive's too, or a search among them, all of them, articles only or books only; in Review, today's set; in Favorites, every
  // highlight you starred, newest starred first, Archive's too, each its passage on three lines (its blocks run
  // together, its bold and italics kept: lib/markdown's passageLine) and its document, as a DocItem looks (which
  // tags an article Article here, beside Book and Podcast), the one on the paper marked (`current`, by its key).
  // The Highlights page shows it, and so does the Reader for a document opened from it (`?from=highlights`), with that
  // document marked (`current`), as the Reader's Highlights tab was, and its Favorites for one opened from a favorite
  // (`?from=favorites/<key>`), that one marked. Each document opens its highlights view in the Reader, keeping
  // where it came from; each favorite its address beside it. A return here loads the lists again in place (`reload`): a
  // document past the first page is still listed, and marked.
  import { onMount, untrack } from 'svelte';
  import { api } from '../lib/api';
  import { BY_DOCUMENT, documentsSaid, FAVORITES, favoriteHref, keyOf, readerHref, REVIEW, SOURCES_TAB, type Kinds, type Tab } from '../lib/highlights';
  import { CONNECT_LABELS, connectHref, countsSaid, HIGHLIGHT_KINDS, SOURCE_NAMES, sourceHref, syncSaid, type SourceKey } from '../lib/highlightsources';
  import { highlightSources } from '../lib/highlightsources.svelte';
  import { byDocument, favorites, highlightsTitle } from '../lib/highlights.svelte';
  import { passageLine } from '../lib/markdown';
  import type { Doc } from '../lib/reading';
  import type { Feed, Feeds } from '../lib/readerfeeds';
  import { current as now } from '../lib/review';
  import { healthStatus } from '../lib/status';
  import { reviewing } from '../lib/review.svelte';
  import { toast } from '../lib/toasts.svelte';
  import AddChoices from './AddChoices.svelte';
  import DocItem from './DocItem.svelte';
  import Icon from './Icon.svelte';
  import ListTabs from './ListTabs.svelte';
  import SourceList, { type SourceSection } from './SourceList.svelte';

  // `source`: the one in the pane, in Sources. `onpicked`: a tab picked that is the page already showing (no
  // address to change), so ListPane folds its widened list all the same. Its title is ListPane's (highlightsTitle).
  let { tab = 'document', current = null, source = null, onpicked }: {
    tab?: Tab; current?: string | null; source?: SourceKey | null; onpicked?: () => void;
  } = $props();
  const inReview = $derived(tab === 'review');
  let q = $state(byDocument.q);
  let feeds = $state<Feed[]>([]);
  // How many documents: every one with highlights, said in the search box, not on its tab, so the four tabs
  // fit the 320px list (with a filter on, the box says what it always did: it searches that kind only); over the list, how many it shows, a search's or a filter's. Favorites' count is over its list too.
  const found = $derived(byDocument.kinds === 'all' && highlightsTitle.documents ? highlightsTitle.said : null);
  const shown = $derived(documentsSaid(byDocument.listing?.total ?? 0));
  // Over the list, how many it shows only when that's not every one, which the title's meta line says already.
  const narrowed = $derived(!!byDocument.q || byDocument.kinds !== 'all');
  const feedName = (d: Doc) => (d.feed_id ? feeds.find((f) => f.id === d.feed_id)?.name ?? d.site_name : null);

  onMount(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      void byDocument.reload();
      void reviewing.load(); // a new day's set
      void favorites.reload();
      if (tab === 'sources') void highlightSources.load().catch(() => {});
    };
    document.addEventListener('visibilitychange', onVisible);
    void byDocument.reload();
    if (tab !== 'review') void reviewing.load(); // the Review tab's own look is enough there (Review.svelte)
    if (tab !== 'favorites') void favorites.reload(); // and the Favorites tab's (Favorites.svelte, beside this)
    void api.get<Feeds>('/reading/feeds').then((r) => (feeds = r.feeds), () => {});
    return () => document.removeEventListener('visibilitychange', onVisible);
  });

  function pick(id: string) {
    const to = id === 'review' ? REVIEW : id === 'favorites' ? FAVORITES : id === 'sources' ? SOURCES_TAB : null;
    if (to) return void (location.hash === to ? onpicked?.() : (location.hash = to));
    if (tab !== 'document' || current) return void (location.hash = BY_DOCUMENT);
    if (byDocument.q) {
      q = byDocument.q = '';
      void byDocument.load();
    }
    onpicked?.();
  }

  /** Documents' filter: all, articles, books or podcast episodes, within the tab or a search. */
  function kinds(value: Kinds) {
    byDocument.kinds = value;
    void byDocument.load();
  }

  // Sources, loaded when its tab shows (its list says so when that failed).
  $effect(() => {
    if (tab === 'sources') untrack(() => void highlightSources.load().catch(() => {}));
  });
  /** Sources: the Reader's own highlights, then each integration that brings them, its health dot as Settings has
   *  it, then each kind whose integration is gone but whose books are still here. */
  const sourceSections = $derived<SourceSection[]>([{ id: 'highlight-sources', title: 'Where your highlights come from', rows: [
    { key: 'reader', href: sourceHref('reader'), name: SOURCE_NAMES.reader, meta: countsSaid(highlightSources.counts.reader, 'reader'), on: source === 'reader' },
    ...(highlightSources.integrations ?? []).map((i) => ({
      key: String(i.id), href: sourceHref(i.id), name: i.name, meta: `${countsSaid(highlightSources.counts[i.kind], i.kind)} · ${syncSaid(i)}`,
      on: source === i.id, off: !i.enabled, bad: i.enabled && healthStatus(i.health) === 'failed', // red words beside a red chip only (docs/UI.md rule 23)
      status: { health: i.health, synced: !!i.last_success_at, syncing: i.syncing },
    })),
    ...HIGHLIGHT_KINDS.filter((k) => highlightSources.counts[k]?.documents && !highlightSources.integrations?.some((i) => i.kind === k)).map((k) => ({
      key: k, href: sourceHref(k), name: SOURCE_NAMES[k], meta: `${countsSaid(highlightSources.counts[k], k)} · not connected`,
      on: source === k, off: true,
    })),
  ] }]);
  let typing: ReturnType<typeof setTimeout> | undefined;
  function search() {
    clearTimeout(typing);
    typing = setTimeout(() => { byDocument.q = q; void byDocument.load(); }, 250);
  }
</script>

<div class="tools">
  <ListTabs label="Highlights" onpick={pick} tabs={[
    { id: 'document', label: 'Documents', on: tab === 'document' },
    { id: 'review', label: 'Review', n: reviewing.now?.left, said: 'left today', on: inReview },
    { id: 'favorites', label: 'Favorites', on: tab === 'favorites' },
    { id: 'sources', label: 'Sources', on: tab === 'sources' },
  ]} />
  {#if tab === 'document'}
    <input class="input" type="search" bind:value={q} oninput={search} placeholder={found ? `Find among ${found}` : 'Find by title, author or site'} aria-label="Find a document you highlighted" />
    <select class="input" value={byDocument.kinds} onchange={(e) => kinds(e.currentTarget.value as Kinds)} aria-label="Show articles, books or podcasts">
      <option value="all">All</option>
      <option value="articles">Articles</option>
      <option value="books">Books</option>
      <option value="podcasts">Podcasts</option>
    </select>
  {/if}
</div>

{#if tab === 'sources'}
  {@const missing = HIGHLIGHT_KINDS.filter((k) => !highlightSources.integrations?.some((i) => i.kind === k))}
  {#if highlightSources.integrations && missing.length}
    <AddChoices choices={missing.map((k) => ({ id: k, label: CONNECT_LABELS[k], icon: k === 'kindle' ? 'book' : 'podcast', href: connectHref(k) }))} />
  {/if}
  {#if !highlightSources.integrations}
    {#if highlightSources.failed}<p class="muted">Couldn’t load your sources. <button class="link" onclick={() => highlightSources.load().catch(() => {})}>Try again</button></p>
    {:else}<p class="muted">Loading…</p>{/if}
  {:else}
    <SourceList sections={sourceSections} />
  {/if}
{:else if inReview}
  {#if reviewing.now?.highlights.length}
    <ol class="day" aria-label="Today’s highlights">
      {#each reviewing.now.highlights as h (h.id)}
        <li class="list-row" class:on={h === now(reviewing.now)} class:done={h.done} aria-current={h === now(reviewing.now) ? 'step' : undefined}>
          <span class="t">{#if h.done}<span class="sr">{'Reviewed: '}</span>{/if}{@html passageLine(h.content)}</span><span class="m">{h.document.title}</span>
        </li>
      {/each}
    </ol>
  {/if}
{:else if tab === 'favorites'}
  {#if !favorites.list}
    {#if favorites.failed}<p class="muted">Couldn’t load your favorites. <button class="link" onclick={() => favorites.load()}>Try again</button></p>
    {:else}<p class="muted">Loading…</p>{/if}
  {:else if !favorites.list.length}
    <p class="muted none" tabindex="-1">Star a highlight to keep it here.</p>
  {:else}
    <p class="count">{favorites.total.toLocaleString()} {favorites.total === 1 ? 'favorite' : 'favorites'}</p>
    <ul aria-label="Your favorites">
      {#each favorites.list as h (keyOf(h))}
        <li>
          <a class="list-row fav" class:on={keyOf(h) === current} href={favoriteHref(keyOf(h))} aria-current={keyOf(h) === current ? 'page' : undefined}>
            <span class="t">{@html passageLine(h.content)}</span>
            <span class="m"><Icon name="starred" size={12} />{h.document.title}</span>
          </a>
        </li>
      {/each}
    </ul>
    {#if favorites.more}<button class="btn quiet more" onclick={() => favorites.loadMore().catch(() => toast('Couldn’t load more', { tone: 'error' }))}>Show more</button>{/if}
  {/if}
{:else}
  <!-- Also over a list: a failed search or reload leaves the one before, with no Show more. -->
  {#if byDocument.failed}<p class="muted">Couldn’t load your highlights. <button class="link" onclick={() => byDocument.reload()}>Try again</button></p>{/if}
  {#if !byDocument.listing}
    {#if !byDocument.failed}<p class="muted">Loading…</p>{/if}
  {:else if !byDocument.docs.length}
    <p class="muted">{byDocument.q ? 'Nothing matches.' : byDocument.kinds === 'books' ? 'No books yet.' : byDocument.kinds === 'podcasts' ? 'No podcasts yet.' : 'No highlights yet.'}</p>
  {:else}
    {#if narrowed}<p class="count">{shown}</p>{/if}
    <ul>
      {#each byDocument.docs as d (d.id)}
        <li><DocItem {d} href={readerHref(d.id, true, 'highlights')} on={d.id === current} feed={feedName(d)} tagKind /></li>
      {/each}
    </ul>
    {#if byDocument.more}<button class="btn quiet more" onclick={() => byDocument.loadMore().catch(() => toast('Couldn’t load more', { tone: 'error' }))}>Show more</button>{/if}
  {/if}
{/if}

<style>
  /* The Reader's list (Reader.svelte), under ListPane's title: its tools and items, the item itself DocItem. */
  .tools { display: grid; gap: var(--s2); margin-bottom: var(--s3); }
  .tools .input { width: 100%; }
  ul { display: grid; gap: 2px; margin: 0 calc(-1 * var(--s2)); padding: 0; list-style: none; }
  li { position: relative; }
  .more { margin: var(--s3) 0 0; }
  .count { margin: 0 0 var(--s1); font-size: var(--fs-sm); color: var(--ink-3); }
  /* A favorite: a row as DocItem's (app.css's .list-row), the passage on three lines; the star filled, in the meta
     line's ink, as every row has one. */
  .fav .t { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .fav .m { display: flex; align-items: center; gap: var(--s1); }
  .none:focus { outline: none; } /* focused in code, when the last star goes: where you are, not a control */
  /* Today's review in the list: rows (app.css's .list-row), each highlight's passage on two lines and its document;
     where you are, as a selected row; answered, quieter. */
  .day { display: grid; gap: 2px; margin: 0 calc(-1 * var(--s2)); padding: 0; list-style: none; }
  .day .t { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .day li.done .t { color: var(--ink-3); font-weight: 400; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
