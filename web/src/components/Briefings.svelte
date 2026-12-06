<script lang="ts">
  // Daily: every briefing an agent sent through loam, at #/daily (the newest) and #/daily/<id>. A full-width page
  // (docs/UI.md, Daily briefing): the title row with ‹ the day › and its place in the archive, `,` and `.` stepping to the
  // older and newer one; what became of it on the right, and a notice above the mail when it didn't go out. The mail
  // itself is shown as it was sent, from its own route in a sandboxed frame: no script, not your origin (the newsletters
  // it summarises are someone else's words), its links opening in a new tab. Send one now, in the overlay (rule 16), lives
  // only here (once in the Daily briefing’s settings → Delivery): the template of the briefing on screen, else (none yet, or
  // its template deleted since) the server's first.
  import { onMount, untrack } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { type Briefing, addNewest, addOlder, archive, dayShort, dayTitle, delivery, statusWord, unsent } from '../lib/briefings';
  import { bind } from '../lib/keys';
  import { PHONE } from '../lib/navthemes.svelte';
  import { theme } from '../lib/theme.svelte';
  import { toast } from '../lib/toasts.svelte';
  import ActionOverlay, { type Tool } from './ActionOverlay.svelte';
  import TitleRow from './TitleRow.svelte';

  const PAGE = 30;
  const phone = new MediaQuery(PHONE); // a phone leaves out the sent line, which would take a line of its own
  let hash = $state(location.hash);
  let briefings = $state<Briefing[] | null>(null);
  let total = $state(0);
  let received = 0; // rows the older pages brought: the next one's offset, so a page that adds nothing still moves on
  let end = $state(false); // a page came back short: no older ones
  let stalled = $state(false); // a later page failed: tried again at your next step, not at once
  let failed = $state(''); // the first page failed: the page says so in place of the mail
  let loading = $state(false);
  let sending = $state(false); // Send one now asked, its answer not in yet
  let linked = $state<Briefing | null>(null); // one opened by its link, fetched on its own: shown before the list reaches it
  let missing = $state<number | null>(null); // a linked id loam has no briefing for
  const picked = $derived(Number(hash.match(/^#\/daily\/(\d+)$/)?.[1] ?? 0) || null);
  const open = $derived(picked ? (briefings?.find((b) => b.id === picked) ?? (linked?.id === picked ? linked : null)) : (briefings?.[0] ?? null));
  const place = $derived(open && briefings ? archive(briefings, end, open.id) : null);

  const why = (err: unknown, said: string) => (err instanceof HttpError ? err.message : said);

  /** The next older page. The first failing says so in place of the mail; a later one in a toast, and is tried again
   *  at your next step. */
  async function more() {
    if (loading || end) return;
    loading = true;
    try {
      const page = await api.get<{ briefings: Briefing[]; total: number }>(`/briefings?limit=${PAGE}&offset=${received}`);
      received += page.briefings.length;
      ({ list: briefings, end } = addOlder(briefings ?? [], page.briefings, PAGE));
      total = page.total;
    } catch (err) {
      if (briefings === null) failed = why(err, 'Couldn’t load your briefings');
      else {
        stalled = true;
        toast(why(err, 'Couldn’t load older briefings'), { tone: 'error' });
      }
    } finally {
      loading = false;
    }
  }

  /** The newest page again, when you come back to the page or sent one: briefings kept since go in front. */
  async function newest() {
    if (briefings === null) return;
    try {
      const page = await api.get<{ briefings: Briefing[]; total: number }>(`/briefings?limit=${PAGE}&offset=0`);
      const got = addNewest(briefings, page.briefings);
      [briefings, total] = [got.list, page.total];
      received += got.added;
    } catch {
      // still the list you had; the next return tries again
    }
  }

  // The archive as far as you go: older pages a step before you reach the oldest loaded, so ‹ is there; and page by page
  // to one opened by its link, which shows meanwhile (fetched on its own), till it has its place.
  $effect(() => {
    if (!briefings || loading || end || stalled || failed) return;
    if (place?.more || (picked && !briefings.some((b) => b.id === picked) && missing !== picked)) void more();
  });

  // One opened by its link that the list doesn't hold yet: fetched on its own, beside the first page, so an old one shows
  // at once and a link to none says so at once.
  $effect(() => {
    const id = picked;
    if (!id || linked?.id === id || missing === id || untrack(() => briefings?.some((b) => b.id === id))) return;
    api.get<Briefing>(`/briefings/${id}`).then((b) => (linked = b), (err) => {
      if (err instanceof HttpError && err.status === 404) missing = id;
      else toast(why(err, 'Couldn’t load this briefing'), { tone: 'error' });
    });
  });

  const go = (b: Briefing | null | undefined) => {
    if (b) location.hash = `#/daily/${b.id}`;
  };

  // Send one now (docs/UI.md, Daily briefing: here only): today's one-off task for the agent with the template's daily
  // one, the template of the briefing on screen (none yet: the server's first).
  async function sendNow() {
    if (sending) return;
    sending = true;
    const tpl = open?.template_id ?? null;
    let named = open?.template ?? null;
    try {
      try {
        await api.post(tpl === null ? '/briefing/run' : `/briefing/run?template=${tpl}`);
      } catch (err) {
        if (tpl === null || !(err instanceof HttpError && err.status === 404)) throw err;
        await api.post('/briefing/run'); // its template deleted since: the server's first, once
        named = null;
      }
      toast(`Your agent writes today’s ${named ?? 'briefing'} now`);
      void newest();
    } catch (err) {
      toast(why(err, 'Something went wrong'), { tone: 'error' });
    } finally {
      sending = false;
    }
  }
  const tools: Tool[] = $derived([{ label: sending ? 'Asking…' : 'Send one now', icon: 'send', onclick: () => void sendNow() }]);

  onMount(() => {
    const onHash = () => {
      hash = location.hash;
      stalled = false; // a step of yours: a page that failed is tried again
    };
    const back = () => {
      if (document.visibilityState === 'visible') void newest();
    };
    window.addEventListener('hashchange', onHash);
    window.addEventListener('focus', back);
    document.addEventListener('visibilitychange', back);
    void more();
    const unbind = bind({
      periodPrev: () => {
        if (!place?.older) stalled = false; // on the oldest loaded after a page failed: `,` tries it again
        go(place?.older);
      },
      periodNext: () => go(place?.newer),
    });
    return () => {
      unbind();
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('focus', back);
      document.removeEventListener('visibilitychange', back);
    };
  });
</script>

{#snippet meta()}
  <!-- docs/UI.md rule 11: ‹ left out on the oldest, › on the newest; 1 is the newest. -->
  <span class="arch">
    {#if place?.older}<a class="step" href="#/daily/{place.older.id}" aria-label="Previous briefing" title="Previous (,)">‹</a>{/if}
    <span class="day">{dayShort(open!, board.today())}</span>
    {#if place?.newer}<a class="step" href="#/daily/{place.newer.id}" aria-label="Next briefing" title="Next (.)">›</a>{/if}
    {#if place?.at}<span class="of">· {place.at} of {total} in the archive</span>{/if}
  </span>
{/snippet}
{#snippet right()}
  <span class="status" data-status={open!.status}>{statusWord(open!, board.tz)}</span>
  <span>from {open!.agent}{#if open!.template} · {open!.template}{#if open!.config_version}, version {open!.config_version}{/if}{/if}</span>
{/snippet}

<main class="page">
  <TitleRow title="Daily briefing" meta={open ? meta : undefined} right={open && !phone.current ? right : undefined} />

  <div class="body">
    {#if failed}
      <p class="muted" role="alert">{failed}</p>
    {:else if picked && missing === picked}
      <p class="muted">No such briefing. <a href="#/daily">The newest one</a></p>
    {:else if picked ? !open : briefings === null}
      <p class="muted">Loading…</p>
    {:else if !open}
      <p class="muted">No briefings yet. Each one your briefing agent sends shows here, as it went out; what it reads and how it’s laid out is in
        <a href="#/daily/settings">the briefing’s settings</a>.</p>
    {:else}
      {#if unsent(open)}
        <!-- It didn't go out (rule 17): the whole sentence, and where to look. -->
        <p class="notice" role="status" class:danger={open.status === 'failed'} class:warn={open.status !== 'failed'}>
          {delivery(open, board.tz)} ·
          {#if open.status === 'held' || open.status === 'unknown'}<a href="#/inbox">open your Inbox</a>{:else}<a href="#/daily/settings">the briefing’s settings</a>{/if}
        </p>
      {/if}
      {#key open.id}
        <iframe title="Briefing of {dayTitle(open)}" src="/ui/api/briefings/{open.id}/html?theme={theme.applied}" sandbox="allow-popups allow-popups-to-escape-sandbox"
                referrerpolicy="no-referrer"></iframe>
      {/key}
    {/if}
  </div>
</main>

<ActionOverlay {tools} label="Quick actions" />

<style>
  /* The page on the Reader's paper (docs/UI.md rule 22), as the mail is. */
  .page { height: 100%; min-height: 0; display: flex; flex-direction: column; background: var(--paper); }
  .arch { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 2px; }
  .day { margin: 0 2px; color: var(--ink-2); font-weight: 500; }
  .of { margin-left: var(--s1); }
  /* At least 24 px square, a pointer's target (WCAG 2.5.8). */
  .step { display: inline-grid; place-items: center; min-width: 24px; min-height: 24px; padding: 0 4px; box-sizing: border-box; border-radius: 4px;
          color: var(--ink-2); font-size: var(--fs-lg); line-height: 1; text-decoration: none; }
  .step:hover { background: var(--hover); color: var(--ink); }
  .status[data-status='failed'] { color: var(--danger); }
  .body { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: var(--s3); padding: var(--s4) var(--s6) 0; }
  .notice a { color: inherit; text-decoration: underline; }
  /* The mail is on the Reader's paper, in loam's theme: its route draws it so, and this is the paper while it loads.
     One sent earlier keeps its own look. */
  iframe { flex: 1; width: 100%; min-height: 0; border: 1px solid var(--line); border-bottom: 0; border-radius: var(--radius) var(--radius) 0 0;
           background: var(--paper); }
  .muted { color: var(--ink-3); }
  @media (max-width: 760px) {
    .body { padding: var(--s3) var(--s4) 0; }
  }
</style>
