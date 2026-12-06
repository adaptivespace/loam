<script lang="ts">
  // The Desk (ADR 0040): each spark's latest front page, screen E1 of the agreed prototype. Read-only: the source
  // leads (the serif), the agent's judgement is one quiet sans line, gold only for the quote from your own note. Every
  // story is a document of your library: its headline opens it in the Reader, its source line the original. What was
  // left out is always there to see. #/desk is the first spark, #/desk/<spark> one, #/desk/<spark>/<edition> one page.
  // A full-width page (docs/UI.md, Desk): the title row with ‹ the page's date › and its place in the spark's archive
  // (`,` and `.` step it), who edited it on the right; the spark tabs below it (`←` and `→` move between them); the
  // overlay's + and `s` start a new spark.
  import { onMount, tick, untrack } from 'svelte';
  import { on } from 'svelte/events';
  import { api, HttpError } from '../lib/api';
  import {
    type Spark, type CheckIn, type Draft, type Edition, type Story, sparkHref, briefHref, briefLines, checkInNote, dateLong, dateShort, deskRoute,
    draftHref, dropped, editionHref, gapAt, inOrder, kicker, movedLine, quietLine, readLine, sourceLine, storyHref, talkHref, titled, toggled,
  } from '../lib/desk';
  import { bind } from '../lib/keys';
  import ActionOverlay, { type Create } from './ActionOverlay.svelte';
  import DeskInterview from './DeskInterview.svelte';
  import Icon from './Icon.svelte';
  import TitleRow from './TitleRow.svelte';
  import { toast } from '../lib/toasts.svelte';

  let hash = $state(location.hash);
  let sparks = $state<Spark[] | null>(null);
  let drafts = $state<Draft[]>([]); // sparks in the making, a provisional tab each, and sparks talked over
  let refused = $state(''); // why your chief of staff can't hold the interview: none picked, or it can't read your library
  let editor = $state<string | null>(null); // who builds the pages; none: none are
  let at = $state('07:00');
  let edition = $state<Edition | null>(null);
  let failed = $state('');
  let missing = $state(false);
  let leftOpen = $state(false);
  let tabs = $state<HTMLElement>();

  const route = $derived(deskRoute(hash));
  const making = $derived(drafts.filter((d) => d.spark_id === null));
  const talking = $derived(route.view === 'draft' ? drafts.find((d) => d.id === route.draft)?.spark_id ?? null : null);
  const spark = $derived(sparks && (route.view === 'page' || route.view === 'brief') ? (route.spark ? sparks.find((b) => b.id === route.spark) : sparks[0]) ?? null : null);
  const sparkId = $derived(spark?.id ?? null); // the sparks reload on every hash change: what depends on the spark goes by its id
  const wanted = $derived(route.edition ?? spark?.latest_edition?.id ?? null);

  async function loadSparks() {
    const was = moves;
    try {
      const [got, open] = await Promise.all([api.get<{ sparks: Spark[]; editor: string | null; at: string }>('/desk/sparks'),
        api.get<{ drafts: Draft[] }>('/desk/drafts')]);
      // A move made since: the order loam answered may be older, so the sparks it answered in the order shown.
      sparks = was === moves ? got.sparks : inOrder(got.sparks, sparks) ?? sparks;
      [editor, at, drafts] = [got.editor, got.at, open.drafts];
    } catch (err) {
      failed = err instanceof HttpError ? err.message : 'Couldn’t load your sparks';
    }
  }

  $effect(() => {
    const id = wanted;
    missing = false;
    leftOpen = false;
    if (!id) return void (edition = null);
    if (untrack(() => edition?.id) === id) return;
    api.get<Edition>(`/desk/editions/${id}`).then((e) => {
      if (wanted !== id) return;
      edition = e;
    }, (err) => {
      if (err instanceof HttpError && err.status === 404) missing = true;
      else failed = err instanceof HttpError ? err.message : 'Couldn’t load this page';
    });
  });

  // The open spark's tab in view, in its strip: the page itself never scrolls sideways.
  $effect(() => {
    void sparkId;
    tabs?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  });

  // The tabs' order: drag a spark's tab left or right, or Alt+← / Alt+→ on it. Pointer events, so a mouse, a pen
  // and a finger all drag; a finger or a pen holds the tab first (HOLD_MS), so a quick swipe still scrolls the strip. A
  // click, or a drag shorter than DRAG_PX, opens the spark. Saved at once; if the save fails, the tabs go back and a toast
  // says so.
  const DRAG_PX = 8;
  const HOLD_MS = 300;
  const EDGE_PX = 40; // a drag this near the strip's edge scrolls it
  let press: { pointer: number; x: number; from: number; timer?: ReturnType<typeof setTimeout> } | null = null;
  let drag = $state<{ from: number; gap: number } | null>(null); // the tab dragged, and the gap (gapAt's) it would drop into
  let dragged = false; // the click that ends a drag opens nothing
  let moved = $state(''); // said politely: "Moved Garden birds to position 2 of 4"
  let saving: Promise<void> = Promise.resolve(); // one save at a time, in the order of the moves: the last move is the one kept
  let round = 0; // a failed save starts a new round: the moves queued behind it are dropped, never sent
  let moves = 0; // each change to the tabs' order here: a load that was out meanwhile doesn't put its older order back
  const dropAt = $derived(drag && drag.gap !== drag.from && drag.gap !== drag.from + 1 ? drag.gap : null); // either side of itself: no move

  function lift() {
    clearTimeout(press?.timer);
    press = null;
    drag = null;
  }

  function pressed(e: PointerEvent, from: number) {
    dragged = false;
    if (e.button !== 0 || !e.isPrimary) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId); // a fast drag's moves come here, off the tab too
    press = { pointer: e.pointerId, x: e.clientX, from };
    if (e.pointerType !== 'mouse') press.timer = setTimeout(() => (drag = { from, gap: from }), HOLD_MS); // a finger or a pen pans
  }

  function dragging(e: PointerEvent) {
    if (!press || e.pointerId !== press.pointer || !tabs) return;
    if (!drag) {
      if (Math.abs(e.clientX - press.x) < DRAG_PX) return;
      if (e.pointerType !== 'mouse') return lift(); // moved before the hold: a swipe, the strip's
      drag = { from: press.from, gap: press.from };
    }
    // staff-engineer: the strip scrolls as the pointer moves near its edge, not while it rests there: enough for a strip
    // a few tabs wider than a phone. A timer that scrolls while it rests is the upgrade, if sparks ever run to dozens.
    const strip = tabs.getBoundingClientRect();
    if (e.clientX < strip.left + EDGE_PX) tabs.scrollLeft -= EDGE_PX / 2;
    else if (e.clientX > strip.right - EDGE_PX) tabs.scrollLeft += EDGE_PX / 2;
    drag.gap = gapAt(e.clientX, [...tabs.querySelectorAll('li.tab')].map((li) => { const r = li.getBoundingClientRect(); return r.left + r.width / 2; }));
  }

  function released(e: PointerEvent) {
    if (!press || e.pointerId !== press.pointer) return;
    const d = drag;
    lift();
    if (!d || !sparks) return;
    dragged = true;
    setTimeout(() => (dragged = false)); // only the click this release makes, if it makes one
    reorder(dropped(sparks, d.from, d.gap), sparks[d.from].id);
  }

  async function nudged(e: KeyboardEvent, from: number) {
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || !sparks) return;
    e.preventDefault(); // Alt+← is the browser's Back too
    const left = e.key === 'ArrowLeft';
    if (left ? from === 0 : from === sparks.length - 1) return;
    const id = sparks[from].id;
    reorder(dropped(sparks, from, left ? from - 1 : from + 2), id);
    await tick();
    tabs?.querySelector<HTMLElement>(`a[href="${sparkHref(id)}"]`)?.focus(); // it moved: the focus stays with it
  }

  // A failed save puts back the order before it, which is loam's (every save before it in its round went through, and
  // the moves queued behind it are dropped), then loads the sparks as loam has them: a spark made elsewhere can't leave
  // the tabs on an order loam doesn't keep. Offline, the order put back stands: a load would only fail and hide the Desk.
  // A load that was out across a move keeps the order the move made (`moves`), with the sparks it brought (a rename, a
  // pause): if loam's sparks differ (one made or deleted elsewhere), the next save is refused (422) and loads them
  // again.
  function reorder(order: Spark[], id: number) {
    const before = sparks;
    if (!before || order.every((b, i) => b.id === before[i].id)) return;
    sparks = order;
    moves++;
    const at = order.findIndex((b) => b.id === id);
    moved = movedLine(order[at].name, at, order.length);
    const mine = round;
    saving = saving.then(async () => {
      if (mine !== round) return; // a move before it failed
      try {
        await api.put<void>('/desk/sparks/order', { ids: order.map((b) => b.id) });
      } catch (err) {
        round++;
        sparks = before;
        moves++;
        moved = '';
        const stale = err instanceof HttpError && err.status === 422; // a spark made or deleted elsewhere since the tabs loaded
        toast(stale ? 'The sparks changed elsewhere; showing the current order' : err instanceof HttpError ? err.message : 'Couldn’t move the spark',
              { tone: 'error' });
        if (!(err instanceof HttpError && err.status === 0)) void loadSparks();
      }
    });
  }

  // A finger's drag doesn't scroll the strip or the page. Not ontouchmove: Svelte makes that passive.
  $effect(() => {
    if (tabs) return on(tabs, 'touchmove', (e) => { if (drag) e.preventDefault(); }, { passive: false });
  });

  // "+ New spark": the spark in the making, or a new interview with your chief of staff (none picked: the page says so).
  let starting = false; // one interview per click, however often the sparks load meanwhile
  $effect(() => {
    if (route.view !== 'new' || sparks === null || starting) return;
    // One with another agent than your chief of staff now (a deleted one, or another pick) can't go on: a new one.
    const going = untrack(() => making.filter((d) => d.with_chief).at(-1));
    if (going) return void location.replace(draftHref(going.id));
    refused = '';
    starting = true;
    api.post<Draft>('/desk/drafts').then((d) => location.replace(draftHref(d.id)), (err) => {
      if (err instanceof HttpError && err.status === 409) refused = err.message;
      else failed = err instanceof HttpError ? err.message : 'Couldn’t start a new spark';
    }).finally(() => (starting = false));
  });

  // Talk it over: the spark's interview, its brief loaded; an open one again.
  $effect(() => {
    if (route.view !== 'talk' || !route.spark || starting) return;
    refused = '';
    starting = true;
    api.post<Draft>(`/desk/sparks/${route.spark}/talk`).then((d) => location.replace(draftHref(d.id)), (err) => {
      if (err instanceof HttpError && err.status === 409) refused = err.message;
      else failed = err instanceof HttpError ? err.message : 'Couldn’t open the conversation';
    }).finally(() => (starting = false));
  });

  // The check-in: from its date on, the card above the lead until it's answered or skipped; before, a quiet note.
  let checkIn = $state<CheckIn | null>(null);
  let worth = $state<string[]>([]);
  let drop = $state<string[]>([]);
  let more = $state('');
  let answering = $state(false);
  $effect(() => {
    const id = sparkId;
    checkIn = null;
    [worth, drop, more] = [[], [], ''];
    if (id) api.get<CheckIn>(`/desk/sparks/${id}/check-in`).then((c) => { if (sparkId === id) checkIn = c; }, () => {});
  });

  async function answerCheckIn() {
    if (!spark || answering) return;
    answering = true;
    try {
      const d = await api.post<Draft>(`/desk/sparks/${spark.id}/check-in`, { worth, drop, text: more.trim() });
      location.hash = draftHref(d.id); // to the conversation, where your chief of staff answers
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t send your check-in', { tone: 'error' });
    } finally {
      answering = false;
    }
  }

  async function skipCheckIn() {
    if (!spark) return;
    try {
      const b = await api.post<Spark>(`/desk/sparks/${spark.id}/check-in/skip`);
      checkIn = { at: b.check_in_at, due: false, items: [] };
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t skip it', { tone: 'error' });
    }
  }

  async function want(s: Story) {
    try {
      const { wanted } = await api.post<{ wanted: boolean }>(`/desk/stories/${s.id}/wanted`);
      s.wanted = wanted;
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t say so', { tone: 'error' });
    }
  }

  const shown = $derived(edition && spark && edition.spark_id === spark.id ? edition : null);
  // Another spark's page, by a link: not this spark's. Derived, so it holds whichever of the sparks and the page loads first.
  const foreign = $derived(!!edition && !!spark && edition.id === wanted && edition.spark_id !== spark.id);

  // A check-in with answers not sent yet: ← → and s don't leave it.
  const unsent = () => !!checkIn?.due && (worth.length > 0 || drop.length > 0 || more.trim() !== '');

  // ← and → (not h and l, which are the planner's): the spark before or after the open one, as its tab would; the focus
  // moves with it when it was on the tabs.
  // Synchronous: the key layer takes anything but false (a Promise too) as handled.
  function stepSpark(e: KeyboardEvent, by: number) {
    const i = sparks && spark ? sparks.findIndex((b) => b.id === spark!.id) : -1;
    const to = i < 0 ? undefined : sparks![i + by];
    if (!e.key.startsWith('Arrow') || !to || unsent()) return false;
    const inTabs = !!tabs?.contains(document.activeElement);
    location.hash = sparkHref(to.id);
    if (inTabs) void tick().then(() => tabs?.querySelector<HTMLElement>(`a[href="${sparkHref(to.id)}"]`)?.focus());
  }
  // `,` and `.`: the page before or after this one.
  function stepEdition(id: number | null | undefined) {
    if (!id || !spark) return false;
    location.hash = editionHref(spark.id, id);
  }
  const create: Create = { label: 'New spark', onclick: () => (location.hash = '#/desk/new') };

  onMount(() => {
    const unbind = bind({
      colPrev: (e) => stepSpark(e, -1), colNext: (e) => stepSpark(e, 1),
      periodPrev: () => stepEdition(shown?.previous_id), periodNext: () => stepEdition(shown?.next_id),
      newSpark: () => (route.view === 'draft' || unsent() ? false : void (location.hash = '#/desk/new')),
    });
    const onHash = () => {
      hash = location.hash;
      failed = ''; // what failed was the page you left
      void loadSparks(); // a spark made, renamed or paused since: the tabs as they are now
    };
    window.addEventListener('hashchange', onHash);
    void loadSparks();
    return () => {
      unbind();
      window.removeEventListener('hashchange', onHash);
    };
  });

</script>

{#snippet source(s: Story)}
  {#if s.url}
    <a class="src" href={s.url} target="_blank" rel="noopener noreferrer">{sourceLine(s)}<Icon name="out" size={13} /><span class="sr-only"> (opens the original)</span></a>
  {:else}
    <span class="src">{sourceLine(s)}</span>
  {/if}
{/snippet}

{#snippet story(s: Story, slot: 'lead' | 'second')}
  <article class="story {slot}" aria-labelledby="desk-{slot}">
    {@render source(s)}
    <h3 class="hl" id="desk-{slot}"><a href={storyHref(s)}>{s.headline}</a></h3>
    {#if titled(s)}<p class="titled">{titled(s)}</p>{/if}
    {#if s.excerpt}<p class="ex">{s.excerpt}</p>{/if}
    {#if s.new_to_notes}
      <div class="added"><span class="label">New to your notes</span><span>{s.new_to_notes}</span></div>
    {/if}
    {#if s.quote}
      <blockquote class="yours">“{s.quote.text}”<cite>Your note, <a class="ink-link" href={storyHref({ document_id: null, note: s.quote })}>{s.quote.title}</a></cite></blockquote>
    {/if}
    {#if s.why}<p class="why">{s.why}</p>{/if}
  </article>
{/snippet}

{#snippet leftOut(rows: Story[], hidden = false)}
  <ul class="rows leftout" id="desk-left" {hidden}>
    {#each rows as s (s.id)}
      <li class="row left"><span class="k">{s.reason}</span><a class="v" href={storyHref(s)}>{s.headline}</a>
        <button type="button" class="btn end" aria-pressed={s.wanted ?? false} onclick={() => want(s)}>I’d have wanted this</button></li>
    {:else}
      <li class="row left"><span class="v">Nothing was left out.</span></li>
    {/each}
  </ul>
{/snippet}

{#snippet meta()}
  {#if shown && spark}
    <!-- docs/UI.md rule 11: ‹ left out on the oldest, › on the newest; 1 is the newest. -->
    <span class="arch">
      {#if shown.previous_id}<a class="step" href={editionHref(spark.id, shown.previous_id)} aria-label="Previous page" title="Previous (,)">‹</a>{/if}
      <time class="day" datetime={shown.date} title={dateLong(shown.date)}>{dateShort(shown.date)}</time>
      {#if shown.next_id}<a class="step" href={editionHref(spark.id, shown.next_id)} aria-label="Next page" title="Next (.)">›</a>{/if}
      <span class="of">· {shown.place} of {shown.archive_total} in the archive</span>
    </span>
  {/if}
{/snippet}
{#snippet right()}{#if shown}<span>Edited by {shown.agent}</span>{/if}{/snippet}

<main class="desk" aria-label="Desk">
  <TitleRow title="Desk" meta={shown && spark ? meta : undefined} right={shown ? right : undefined} />

  {#if sparks && !editor}
    <p class="notice warn lane" role="status">No Desk editor is picked, so no pages are built. <a href="#/desk/settings">Pick one in the Desk’s settings</a></p>
  {/if}
  {#if sparks}
    <nav class="sparks" class:dragging={drag} aria-label="Sparks" bind:this={tabs}>
      <ul>
        {#each sparks as b, i (b.id)}
          <li class="tab" class:lifted={drag?.from === i} class:before={dropAt === i} class:after={dropAt === sparks.length && i === sparks.length - 1}>
            <a href={sparkHref(b.id)} aria-current={b.id === spark?.id || b.id === talking ? 'page' : undefined} draggable="false"
               aria-keyshortcuts="Alt+ArrowLeft Alt+ArrowRight" onpointerdown={(e) => pressed(e, i)} onpointermove={dragging} onpointerup={released}
               onpointercancel={lift} onkeydown={(e) => nudged(e, i)} oncontextmenu={(e) => { if (drag) e.preventDefault(); }}
               onclick={(e) => { if (dragged) { e.preventDefault(); dragged = false; } }}><span class="code">{b.code}</span>{b.name}</a></li>
        {/each}
        {#each making as d (d.id)}
          <li><a class="draft" href={draftHref(d.id)} aria-current={route.view === 'draft' && route.draft === d.id ? 'page' : undefined}>
            {#if d.code}<span class="code">{d.code}</span>{/if}{d.name ?? 'New spark'}<span class="sr-only"> (being set up)</span></a></li>
        {/each}
      </ul>
    </nav>
    <div class="sr-only" aria-live="polite">{moved}</div>
  {/if}

  <div class="wrap">
    {#if failed}
      <p class="muted" role="alert">{failed}</p>
    {:else if sparks === null}
      <p class="muted">Loading…</p>
    {:else if route.view === 'new' || route.view === 'talk'}
      {#if refused}
        <p class="empty" role="status">{refused}. <a href="#/settings/agents">Open Settings → Agents</a></p>
      {:else}<p class="muted">Opening the conversation…</p>{/if}
    {:else if route.view === 'draft' && route.draft}
      {#key route.draft}<DeskInterview id={route.draft} onadded={(b) => { void loadSparks(); location.hash = sparkHref(b); }} />{/key}
    {:else if !spark}
      <p class="empty">{sparks.length ? 'No such spark.' : 'No sparks yet.'} A spark is a subject your Desk follows, with a front page of its own: start one with
        <a href="#/desk/new">New spark</a>, by talking to your chief of staff.</p>
    {:else}
      {#if shown?.is_first}
        <section class="banner" aria-labelledby="desk-first">
          <div>
            <p class="label" id="desk-first">First edition</p>
            <p>Built from your conversation with your chief of staff. Anything off? Say so and the next page changes.</p>
          </div>
          <div class="actions">
            <a class="btn primary" href={talkHref(spark.id)}><Icon name="chat" size={16} />Talk it over</a>
            <a class="btn" href={briefHref(spark.id)}>See the brief</a>
          </div>
        </section>
      {/if}

      <div class="spark">
        <div class="name"><span class="chip">{spark.code}</span><h2>{spark.name}</h2></div>
        <p class="brief"><span class="k">Brief:</span> {spark.brief.follows}</p>
        {#if !shown?.is_first}<a class="btn" href={talkHref(spark.id)}><Icon name="chat" size={16} />Talk it over</a>{/if}
      </div>

      {#if checkIn?.due && route.view === 'page'}
        <section class="checkin-card" aria-labelledby="desk-checkin-h">
          <h2 id="desk-checkin-h">Check-in</h2>
          <p class="lede">Two weeks in, or four since the last time: is {spark.name} right?</p>
          {#each [['What was worth it?', 'worth'], ['What should I drop?', 'drop']] as [question, which] (which)}
            <div class="question">
              <p class="q" id="desk-q-{which}">{question}</p>
              {#if checkIn.items.length}
                <div class="choices" role="group" aria-labelledby="desk-q-{which}">
                  {#each checkIn.items as item (item.document_id)}
                    {@const picked = (which === 'worth' ? worth : drop).includes(item.document_id)}
                    <button type="button" class="btn choice" aria-pressed={picked}
                            onclick={() => (which === 'worth' ? (worth = toggled(worth, item.document_id)) : (drop = toggled(drop, item.document_id)))}>{item.headline}</button>
                  {/each}
                </div>
              {/if}
            </div>
          {/each}
          <label class="field"><span>Anything else</span><textarea class="input" rows="2" bind:value={more}></textarea></label>
          <div class="actions">
            <button class="btn primary" type="button" onclick={answerCheckIn} disabled={answering || !(worth.length || drop.length || more.trim())}>Send to your chief of staff</button>
            <button class="btn" type="button" onclick={skipCheckIn}>Skip</button>
          </div>
        </section>
      {/if}

      {#if route.view === 'brief'}
        <section class="whole-brief" aria-labelledby="desk-brief-h">
          <h2 id="desk-brief-h">The brief</h2>
          <ul class="rows">
            {#each briefLines({ brief: { ...spark.brief, starts_from: spark.brief.starts_from ? { ...spark.brief.starts_from, title: spark.brief.starts_from.path.split('/').at(-1)!.replace(/\.md$/, '') } : undefined },
                                provenance: spark.provenance, where: spark.where, at }) as l (l.key)}
              <li class="row"><span class="k">{l.label}</span><span class="v">{l.value}{#if l.from}<span class="from"> · {l.from}</span>{/if}</span></li>
            {/each}
          </ul>
          <div class="actions">
            <a class="btn primary" href={talkHref(spark.id)}><Icon name="chat" size={16} />Talk it over</a>
            <a class="btn" href={sparkHref(spark.id)}>Back to the page</a>
          </div>
        </section>
      {:else if missing || foreign}
        <p class="empty">No such page. <a href={sparkHref(spark.id)}>The latest one</a></p>
      {:else if !wanted}
        <p class="empty">No page yet. {editor ? `The first comes at the next ${at}.` : 'None comes until a Desk editor is picked.'}</p>
        {#if checkIn && !checkIn.due && checkIn.at}
          <p class="checkin"><Icon name="clock" size={18} /><span>{checkInNote(checkIn.at)}</span></p>
        {/if}
      {:else if !shown}
        <p class="muted">Loading…</p>
      {:else}
        <div class="front">
          {#if shown.lead}
            <div class="stories">
              {@render story(shown.lead, 'lead')}
              {#if shown.second}{@render story(shown.second, 'second')}{/if}
            </div>
          {:else}
            <p class="quiet">{quietLine(spark)}</p>
          {/if}

          {#if shown.rail.length}
            <ul class="rail" aria-label="More on this spark">
              {#each shown.rail as s (s.id)}
                <li><a href={storyHref(s)}><span class="kick">{kicker(s)} →</span><span class="t">{s.headline}</span>{#if titled(s)}<span class="titled">{titled(s)}</span>{/if}</a></li>
              {/each}
            </ul>
          {/if}

          {#if shown.undercurrents.length}
            <section class="sec" aria-labelledby="desk-under">
              <div class="sec-head"><h2 id="desk-under">Undercurrents</h2></div>
              <ul class="rows">
                {#each shown.undercurrents as s (s.id)}
                  <li class="row"><span class="k">{s.label}</span><span class="v">{s.excerpt}</span>
                    {#if s.url}<a class="end u-src" href={s.url} target="_blank" rel="noopener noreferrer">{s.source ?? 'Source'}<span class="sr-only"> (opens the original)</span></a>{/if}</li>
                {/each}
              </ul>
            </section>
          {/if}

          {#if shown.quiet}
            <section class="sec" aria-labelledby="desk-left-h">
              <div class="sec-head"><h2 id="desk-left-h">Left out, and why</h2><p class="why">{readLine(shown)}</p></div>
              {@render leftOut(shown.left_out)}
            </section>
          {:else}
            <div>
              <p class="foot">{readLine(shown)}
                <button type="button" class="link" aria-expanded={leftOpen} aria-controls="desk-left" onclick={() => (leftOpen = !leftOpen)}>
                  {leftOpen ? 'Hide what was left out' : 'Show what was left out'}</button></p>
              {@render leftOut(shown.left_out, !leftOpen)}
            </div>
          {/if}
          {#if checkIn && !checkIn.due && checkIn.at}
            <p class="checkin"><Icon name="clock" size={18} /><span>{checkInNote(checkIn.at)}</span></p>
          {/if}
        </div>
      {/if}
    {/if}
  </div>
</main>

<ActionOverlay {create} label="Quick actions" />

<style>
  /* On the Reader's paper, its labels in DM Sans and words to read in the serif. Positioned, as the body is:
     a .sr-only inside this scroll container stays inside it and never widens the page. */
  .desk { position: relative; flex: 1; min-height: 0; overflow: auto; background: var(--paper); color: var(--paper-ink); font-family: var(--sans); }
  .wrap { max-width: 1120px; margin: 0 auto; padding: var(--s5) var(--s6) 120px; container-type: inline-size; }
  .notice.lane { margin: var(--s3) var(--s6) 0; }
  /* Every Desk control is a finger's size (≥ 44 px), loam's .btn look otherwise. */
  .desk :global(.btn) { min-height: 44px; height: auto; padding: 0 var(--s4); color: var(--ink); text-decoration: none; }
  .desk :global(.btn.primary) { color: var(--accent-ink); } /* the ink above would put --ink on --accent: about 2:1 */
  .desk a { color: var(--accent); }
  .muted, .empty { color: var(--ink-3); }
  .empty { max-width: 60ch; padding-top: var(--s5); font-size: var(--fs-lg); line-height: 1.5; }
  .empty a { font-weight: 500; }
  .notice { margin: 0 0 var(--s3); font-size: var(--fs-md); }
  .notice a { display: inline-flex; align-items: center; min-height: 44px; color: inherit; font-weight: 600; text-decoration: underline; text-underline-offset: 2px; }

  /* The title row's archive (rule 11), as the Daily briefing's. */
  .arch { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 2px; }
  .day { margin: 0 2px; color: var(--ink-2); font-weight: 500; }
  .of { margin-left: var(--s1); }
  /* A finger's size, as every Desk control (≥ 44 px), without making the row taller. */
  .desk .step { display: inline-flex; align-items: center; justify-content: center; min-width: 44px; min-height: 44px; margin: -12px -10px;
                border-radius: var(--radius); color: var(--ink-2); font-size: var(--fs-lg); line-height: 1; text-decoration: none; }
  .desk .step:hover { background: var(--hover); color: var(--ink); }

  /* The sparks: ListTabs' signal, bold ink over an ink rule; links, since each is a route. The strip scrolls by
     itself and is positioned, so nothing inside it can widen the page. */
  .sparks { position: relative; padding: 0 var(--s6); border-bottom: 1px solid var(--line-strong); overflow-x: auto; scrollbar-width: thin; }
  .sparks ul { list-style: none; margin: 0; padding: 0; display: flex; gap: 2px; }
  .sparks a { display: inline-flex; align-items: center; gap: 6px; height: 44px; padding: 0 var(--s2); white-space: nowrap; color: var(--ink-2); text-decoration: none;
             font-size: var(--fs-lg); border-radius: var(--radius) var(--radius) 0 0; }
  .sparks a:hover { background: var(--hover); color: var(--ink); }
  .sparks a[aria-current='page'] { color: var(--ink); font-weight: 600; box-shadow: inset 0 -2px 0 var(--ink); }
  .sparks a:focus-visible { outline-offset: -2px; }
  .code { font: 500 var(--fs-xs) / 1 var(--mono); letter-spacing: 0.04em; color: var(--ink-3); }
  .sparks a[aria-current='page'] .code { color: var(--ink-2); }
  /* Dragging a tab: the tab dims, and an accent bar stands in the gap it drops into. */
  .sparks .tab { position: relative; }
  .sparks .tab a { user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
  .sparks.dragging, .sparks.dragging a { cursor: grabbing; }
  .sparks .lifted a { opacity: 0.45; }
  .sparks .before::before, .sparks .after::after { content: ''; position: absolute; top: 6px; bottom: 6px; width: 3px; border-radius: 2px; background: var(--accent); }
  .sparks .before::before { left: 0; }
  .sparks .after::after { right: 0; }
  .sparks a.draft .code { padding: 3px 4px; border: 1px dashed var(--ink-3); border-radius: 4px; }

  .spark { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s4); padding: var(--s3) 0; border-bottom: 1px solid var(--paper-line); }
  .name { display: flex; align-items: center; gap: var(--s2); min-width: 0; }
  .chip { font: 600 var(--fs-xs) / 1 var(--mono); letter-spacing: 0.04em; padding: 4px 6px; border: 1px solid var(--line-strong); border-radius: 4px; color: var(--ink); }
  .spark h2 { margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  .brief { flex: 1 1 320px; min-width: 0; margin: 0; color: var(--ink-2); font-size: var(--fs-md); line-height: 1.5; overflow-wrap: break-word; }
  .brief .k { color: var(--ink-3); }

  /* State in ink on the hover tint, never gold: gold is your own note's. */
  .banner { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s3) var(--s5); margin-top: var(--s4); padding: var(--s4); border-radius: var(--radius); background: var(--hover); }
  .banner > div { flex: 1 1 360px; min-width: 0; }
  .banner .label { margin: 0; }
  .banner .actions, .checkin-card .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
  /* The check-in: state in ink on the hover tint, as the banner; its answers as tappable buttons. */
  .checkin-card { display: grid; gap: var(--s3); margin-top: var(--s4); padding: var(--s4); border-radius: var(--radius); background: var(--hover); }
  .checkin-card h2 { margin: 0; font-size: var(--fs-lg); font-weight: 700; }
  .checkin-card .lede, .checkin-card .q { margin: 0; color: var(--ink); font-size: var(--fs-lg); line-height: 1.5; }
  .checkin-card .q { font-weight: 600; }
  .question { display: grid; gap: var(--s2); }
  .choices { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .choice { text-align: left; padding: var(--s2) var(--s4); background: var(--surface); font: 400 16px / 1.3 var(--serif); }
  .field { display: grid; gap: 6px; max-width: 640px; }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .field textarea { height: auto; padding: var(--s2) var(--s3); line-height: 1.4; resize: vertical; font-size: var(--fs-lg); }
  .checkin { display: flex; gap: var(--s3); align-items: flex-start; margin: 0; padding: var(--s3) var(--s4); border-radius: var(--radius); background: var(--hover);
             color: var(--ink-2); font-size: var(--fs-md); line-height: 1.5; }
  .whole-brief { display: grid; gap: var(--s3); padding-top: var(--s5); }
  .whole-brief h2 { margin: 0; font: 500 24px / 1.2 var(--serif); }
  .whole-brief .from { font: 400 var(--fs-sm) / 1.4 var(--sans); color: var(--paper-muted); }
  .whole-brief .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .banner .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .btn[aria-pressed='true'] { background: var(--accent-soft); border-color: var(--accent); color: var(--ink); font-weight: 600; }
  .banner p:not(.label) { margin: var(--s1) 0 0; font-size: var(--fs-lg); line-height: 1.5; color: var(--ink); }

  /* The front page: content first (the serif), the agent's judgement second (one quiet sans line). */
  .front { display: grid; gap: var(--s6); padding-top: var(--s6); }
  .stories { display: grid; gap: var(--s5) var(--s6); }
  @container (min-width: 700px) {
    .stories { grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); }
    .second { border-left: 1px solid var(--paper-line); padding-left: var(--s6); }
  }
  @container (max-width: 699px) { .second { border-top: 1px solid var(--paper-line); padding-top: var(--s5); } }
  .story { display: flex; flex-direction: column; gap: var(--s3); min-width: 0; }
  .src { align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; min-height: 44px; margin: -12px 0 -10px; max-width: 100%;
         font: 600 var(--fs-xs) / 1.3 var(--sans); letter-spacing: 0.08em; text-transform: uppercase; text-decoration: none; overflow-wrap: anywhere;
         color: var(--paper-muted); }
  a.src { color: var(--paper-muted); }
  a.src:hover { color: var(--paper-ink); }
  .hl { margin: 0; font: 500 clamp(28px, 3.4vw, 40px) / 1.1 var(--serif); letter-spacing: -0.015em; text-wrap: balance; overflow-wrap: break-word; }
  .second .hl { font-size: 24px; line-height: 1.15; }
  .hl a { color: inherit; text-decoration: none; }
  .hl a:hover { text-decoration: underline 1px var(--line-strong); text-underline-offset: 5px; }
  .ex { margin: 0; font: 400 19px / 1.55 var(--serif); overflow-wrap: break-word; }
  .second .ex { font-size: 17px; }
  /* The source's own title under a headline the editor wrote: so its wording is plainly the editor's. */
  .titled { margin: -6px 0 0; font: 400 var(--fs-sm) / 1.4 var(--sans); color: var(--paper-muted); overflow-wrap: anywhere; }
  .rail .titled { margin: 0; }
  .why { margin: 0; font: 400 var(--fs-sm) / 1.5 var(--sans); color: var(--paper-muted); }
  .added { display: grid; gap: var(--s1); margin: var(--s1) 0 0; padding-top: var(--s3); border-top: 1px solid var(--paper-line); font-size: var(--fs-lg);
           line-height: 1.5; color: var(--ink-2); }
  /* Your own note's words: the gold rail loam gives a quote in a note and a highlight's edge. The one gold on the page. */
  .yours { margin: 0; padding-left: var(--s3); border-left: 2px solid var(--paper-mark-edge); font: italic 400 17px / 1.45 var(--serif); color: var(--ink-2); }
  .yours cite { display: block; margin-top: var(--s1); font: normal 500 var(--fs-sm) / 1.4 var(--sans); color: var(--paper-muted); }
  /* Links in the paper are ink with a thin rule (Reader.svelte). */
  .ink-link, .row a.v { color: var(--paper-ink); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
  .ink-link:hover, .row a.v:hover { text-decoration-color: currentColor; }
  .quiet { margin: 0; font: 400 24px / 1.3 var(--serif); color: var(--paper-ink); }

  /* The rail: a rule between cards, however they wrap. */
  .rail { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; overflow: hidden; border-block: 1px solid var(--paper-line); }
  .rail li { flex: 1 1 200px; min-width: 0; margin: -1px 0 0 -1px; border-left: 1px solid var(--paper-line); border-top: 1px solid var(--paper-line); }
  .rail a { height: 100%; min-height: 44px; display: flex; flex-direction: column; gap: var(--s2); padding: var(--s4); color: var(--paper-ink); text-decoration: none; }
  .rail a:hover { background: var(--hover); }
  .rail a:focus-visible { outline-offset: -2px; }
  .kick { font: 600 var(--fs-xs) / 1.3 var(--sans); letter-spacing: 0.08em; text-transform: uppercase; color: var(--paper-muted); }
  .rail .t { font: 400 17px / 1.3 var(--serif); overflow-wrap: break-word; }

  .sec { border-top: 1px solid var(--line-strong); padding-top: var(--s4); }
  .sec-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: var(--s1) var(--s3); margin-bottom: var(--s1); }
  .sec h2 { margin: 0; font: 500 24px / 1.2 var(--serif); letter-spacing: -0.01em; }
  .rows { list-style: none; margin: 0; padding: 0; }
  .row { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s5); padding: var(--s3) 0; border-bottom: 1px solid var(--paper-line); }
  .row .k { flex: 0 0 150px; font: 600 var(--fs-xs) / 1.6 var(--sans); letter-spacing: 0.08em; text-transform: uppercase; color: var(--paper-muted); }
  .row .v { flex: 1 1 340px; min-width: 0; font: 400 18px / 1.45 var(--serif); overflow-wrap: break-word; }
  .row.left .v { color: var(--ink-2); }
  .row a.v { display: inline-flex; align-items: center; min-height: 44px; margin: -12px 0; }
  .row .end { flex: none; margin-left: auto; }
  .u-src { display: inline-flex; align-items: center; min-height: 44px; margin: -12px 0; font: 500 var(--fs-sm) / 1 var(--sans); white-space: nowrap;
           color: var(--paper-muted); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
  a.u-src { color: var(--paper-muted); }
  a.u-src:hover { color: var(--paper-ink); }
  .foot { margin: 0; font: 400 var(--fs-sm) / 1.5 var(--sans); color: var(--paper-muted); }
  .link { min-height: 44px; padding: 0; border: 0; background: none; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font: inherit; font-weight: 500; }
  .link:hover { color: var(--ink); }
  .leftout { margin-top: var(--s3); }

  @media (max-width: 760px) {
    .wrap { padding: var(--s4) var(--s4) 160px; }
    .sparks { padding: 0 var(--s4); }
    .notice.lane { margin-inline: var(--s4); }
  }
</style>
