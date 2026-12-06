<script lang="ts">
  // A source of highlights in Highlights' pane: the Reader's own, an integration that brings books with their
  // highlights (Kindle, Snipd), or a kind whose integration is gone, its books still here. What it holds, its last sync
  // and any error as Settings → Sources says them, its actions (Sync now where loam pulls it, Pause or Resume, Settings
  // for the rest: its login, its token, the extension's line), and its documents, newest highlight first, each opening its
  // highlights in the Reader, its way back this pane, where its row then has the focus. While it syncs,
  // its state is looked at again every 1.5 s, as Settings' page does, and its documents once it has synced.
  import { api, HttpError } from '../lib/api';
  import { fromPane, readerHref } from '../lib/highlights';
  import { CONNECT_LABELS, connectHref, countsSaid, isHighlightKind, pulls, SOURCE_NAMES, sourceHref, SOURCES_TAB, syncSaid, type SourceKey } from '../lib/highlightsources';
  import { takeRow } from '../lib/highlights.svelte';
  import { highlightSources } from '../lib/highlightsources.svelte';
  import { KIND_LABELS } from '../lib/integrations.svelte';
  import type { Doc } from '../lib/reading';
  import { toast } from '../lib/toasts.svelte';
  import DocItem from './DocItem.svelte';
  import SourcePane from './SourcePane.svelte';

  let { key }: { key: SourceKey } = $props();
  const integration = $derived(typeof key === 'number' ? highlightSources.integrations?.find((i) => i.id === key) ?? null : null);
  /** Its documents' `origin`: `reader`, or a kind, the integration's or the one gone. */
  const way = $derived(key === 'reader' ? 'reader' : typeof key === 'string' ? key : integration?.kind ?? null);
  const counts = $derived(way ? highlightSources.counts[way] : undefined);

  let docs = $state<Doc[] | null>(null);
  let docsFailed = $state(false);
  let total = $state(0);
  let busy = $state('');
  let tries = $state(0); // Try again
  // When it last synced, as a value: every load of the sources replaces `integration`, and only a new sync is news.
  const syncedAt = $derived(integration?.last_success_at ?? null);
  let asked = 0; // the documents asked for last: an older answer, for any source, never overwrites a newer one
  // Its documents: as the source changes, once it has synced again, and on Try again.
  $effect(() => {
    const origin = way;
    void syncedAt;
    void tries;
    docsFailed = false;
    const n = ++asked;
    if (!origin) return void (docs = null);
    api.get<{ documents: Doc[]; total: number }>(`/reading/documents?highlighted=true&origin=${origin}&order=highlight&limit=30`).then((got) => {
      if (n !== asked) return; // asked again meanwhile
      docs = got.documents;
      total = got.total;
    }, () => {
      if (n === asked) docsFailed = true;
    });
  });
  // Back from the Reader (as Documents): once its documents are here, the row of what it showed; once they
  // failed, none (the hand-off used up).
  let rows: HTMLElement | undefined = $state();
  $effect(() => takeRow(!!docs || docsFailed, () => rows));
  // While it syncs (Sync now, or its own schedule), its state again every 1.5 s, until it's done.
  $effect(() => {
    if (!integration?.syncing) return;
    const timer = setInterval(() => void highlightSources.load().catch(() => {}), 1500);
    return () => clearInterval(timer);
  });
  // An integration that's gone (deleted in Settings, a stale link), or a kind with nothing of it: the list.
  $effect(() => {
    if (!highlightSources.integrations) return;
    if (typeof key === 'number' && !integration) return location.replace(SOURCES_TAB);
    if (typeof key !== 'string' || key === 'reader') return;
    // A kind connected again (Connect, saved in Settings, then Back): its integration's pane.
    const connected = highlightSources.integrations.find((i) => i.kind === key);
    if (connected) location.replace(sourceHref(connected.id));
    else if (!isHighlightKind(key) || !highlightSources.counts[key]) location.replace(SOURCES_TAB);
  });

  /** An action, then the sources again; a reload that fails after it worked isn't the action's failure. */
  async function act(what: string, fn: () => Promise<void>) {
    if (busy) return;
    busy = what;
    try {
      await fn();
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
      return;
    } finally {
      busy = '';
    }
    void highlightSources.load().catch(() => {});
  }
  const sync = (id: number) => act('sync', async () => {
    await api.post(`/integrations/${id}/sync`);
    toast('Syncing now');
  });
  const toggle = (id: number, enabled: boolean) => act('toggle', async () => {
    await api.patch(`/integrations/${id}`, { enabled });
    toast(enabled ? 'Resumed' : 'Paused: loam takes nothing from it until you resume it');
  });
</script>

{#if key === 'reader'}
  <SourcePane kind={SOURCE_NAMES.reader} title="Your Reader highlights"
    lines={[{ text: countsSaid(counts, 'reader') }, { text: 'Made as you read, in articles, newsletters and feeds’ posts.' }]}>
    {@render latest()}
  </SourcePane>
{:else if integration}
  {@const i = integration}
  <SourcePane kind={KIND_LABELS[i.kind] ?? i.kind} title={i.name} lines={[
    { text: countsSaid(counts, i.kind) },
    { text: syncSaid(i) },
    ...(i.last_error ? [{ text: i.last_error, bad: true }] : []),
  ]}>
    {#snippet actions()}
      {#if pulls(i)}
        <button class="btn" onclick={() => sync(i.id)} disabled={!!busy || i.syncing || !i.enabled}>{busy === 'sync' || i.syncing ? 'Syncing…' : 'Sync now'}</button>
      {/if}
      <button class="btn" onclick={() => toggle(i.id, !i.enabled)} disabled={!!busy}>{i.enabled ? 'Pause' : 'Resume'}</button>
      <a class="btn quiet" href="#/settings/sources/{i.id}">Settings</a>
    {/snippet}
    {@render latest()}
  </SourcePane>
{:else if typeof key === 'string' && isHighlightKind(key) && counts && !highlightSources.integrations?.some((i) => i.kind === key)}
  {@const kind = key}
  <SourcePane kind={KIND_LABELS[kind] ?? kind} title={SOURCE_NAMES[kind]}
    lines={[{ text: countsSaid(counts, kind) }, { text: 'Its integration is gone: what it brought stays here, and nothing new comes in.' }]}>
    {#snippet actions()}
      <a class="btn" href={connectHref(kind)}>{CONNECT_LABELS[kind]}</a>
    {/snippet}
    {@render latest()}
  </SourcePane>
{:else}
  <p class="pick">{highlightSources.failed ? 'Couldn’t load your sources.' : 'Loading…'}</p>
{/if}

{#snippet latest()}
  <h2 class="latest">Newest highlights first{#if docs && total > docs.length}<span class="n"> · {docs.length} of {total}</span>{/if}</h2>
  {#if docsFailed}
    <p class="muted">Couldn’t load its documents. <button class="link" onclick={() => tries++}>Try again</button></p>
  {:else if docs === null}
    <p class="muted">Loading…</p>
  {:else if !docs.length}
    <p class="muted">No highlights from it yet.</p>
  {:else}
    <ul class="docs" bind:this={rows}>
      {#each docs as d (d.id)}<li><DocItem {d} href={readerHref(d.id, true, fromPane(sourceHref(key)))} tagKind /></li>{/each}
    </ul>
  {/if}
{/snippet}

<style>
  .pick { margin: 30vh auto 0; text-align: center; color: var(--ink-3); }
  .latest { margin: 0 0 var(--s2); font-size: var(--fs-xs); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-3); }
  .latest .n { font-weight: 400; letter-spacing: 0; text-transform: none; }
  .docs { list-style: none; margin: 0 calc(-1 * var(--s2)); padding: 0; display: grid; gap: 2px; }
</style>
