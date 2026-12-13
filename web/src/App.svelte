<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { api, HttpError, onUnauthorized } from './lib/api';
  import { connection } from './lib/connection.svelte';
  import { events, fetchEvents, keptEvents } from './lib/events.svelte';
  import { exact, dateIn, timeIn } from './lib/format';
  import { offline, shown, type Range } from './lib/offline';
  import { outbox } from './lib/outbox.svelte';
  import { filter, filterLabel } from './lib/filter.svelte';
  import { settingsRedirect } from './lib/settings';
  import { highlightsRedirect } from './lib/highlights';
  import { gateway } from './lib/gateway.svelte';
  import { hookCalls } from './lib/hookcalls.svelte';
  import { integrations } from './lib/integrations.svelte';
  import { board, focusHash, focusOf } from './lib/board.svelte';
  import { bind, install } from './lib/keys';
  import { stayInLoam } from './lib/loamlinks';
  import { hashOf, startPage } from './lib/startpage.svelte';
  import { navThemes, PHONE } from './lib/navthemes.svelte';
  import { adoptKept, endSession, loadMe, logOut, onWiped, session } from './lib/session.svelte';
  import { takeResetToken, takeSetupToken } from './lib/setuplink';
  import { sharedHref } from './lib/readerfeeds';
  import { fetchGoals, store, type Goal } from './lib/store.svelte';
  import { suggestions } from './lib/suggestions.svelte';
  import { tagStore } from './lib/tagstore.svelte';
  import { contactsRedirect } from './lib/contacts';
  import { decisions } from './lib/decisions.svelte';
  import { unplanned } from './lib/unplanned.svelte';
  import { needs } from './lib/needs.svelte';
  import { refusals } from './lib/refusals.svelte';
  import { known, nextStep, type Step, type StepName } from './lib/walkthrough';
  import { agentStore } from './lib/agentstore.svelte';
  import { asked as updateAsked } from './lib/updating';
  import AuthFrame from './components/AuthFrame.svelte';
  import Board from './components/Board.svelte';
  import CouldntSync from './components/CouldntSync.svelte';
  import HelpOverlay from './components/HelpOverlay.svelte';
  import PlannerActions from './components/PlannerActions.svelte';
  import ForgotPassword from './components/ForgotPassword.svelte';
  import Login from './components/Login.svelte';
  import ResetPassword from './components/ResetPassword.svelte';
  import SessionModal from './components/SessionModal.svelte';
  import Settings from './components/Settings.svelte';
  import Setup from './components/Setup.svelte';
  import Sidebar from './components/Sidebar.svelte';
  import SearchPalette from './components/SearchPalette.svelte';
  import Toasts from './components/Toasts.svelte';
  import TabBar from './components/TabBar.svelte';
  import ThemeBar from './components/ThemeBar.svelte';
  import Walkthrough from './components/Walkthrough.svelte';
  import PageSettings from './components/PageSettings.svelte';
  import { pageSettingsOf } from './lib/pagesettings';
  import { pageOf, sectionOf } from './mockups/pages';

  type Route = 'loading' | 'setup' | 'login' | 'forgot' | 'reset' | 'walkthrough' | 'app' | 'unreachable';
  let route = $state<Route>('loading');
  let walkthrough = $state<Step[]>([]);
  let reopened = $state<StepName>(); // the screen Settings → Setup opened again: back to Settings once it's left
  let notice = $state('');
  // The setup link's token, out of the address bar before the start page below sets its hash
  const setupToken = takeSetupToken();
  // A password reset link's, the same way: its page comes first, whatever the session; null when it isn't one
  const resetToken = takeResetToken();
  // Android's Share lands on Save a page, as the bookmarklet does, logged in or after the login
  const shared = sharedHref(location);
  if (shared) history.replaceState(null, '', shared);
  // loam opens on its start page, chosen in Settings → Appearance; with none chosen, a phone on today's Day focus,
  // anything else on Horizons. A link to any section still opens it.
  if (!location.hash) {
    const to = hashOf(startPage.section(matchMedia(PHONE).matches).id);
    if (to !== '#/') location.replace(to);
  }
  let hash = $state(location.hash);
  const page = $derived(pageOf(hash));
  const ownSettings = $derived(pageSettingsOf(hash)); // a page's own settings, in place of the page
  let waiting: (() => void)[] = [];
  /** Opened offline on what's kept: the session hasn't been read, so there is no CSRF token for a write yet. */
  let kept = false;
  let booting: Promise<void> | undefined;
  /** On the kept view, boot for real (one at a time): the session, its CSRF token, and the board from the server. */
  const reboot = () => void (kept && route === 'app' && (booting ??= boot().finally(() => (booting = undefined))));
  /** Log out (Settings, Sessions' "This browser", or the "Needs a connection" panel offline), once you've said the
   *  changes not on the server yet may go. The wipe then brings the login, in every tab (loggedOut). */
  async function logout() {
    // Every tab's, from the database, and this tab's not on disk yet (seq 0) or kept in memory only (IndexedDB refused).
    const rows = (await offline.queued<{ seq: number }>()) ?? [];
    const n = new Set([...rows, ...outbox.entries].map((e) => e.seq || e)).size;
    const [have, them] = n === 1 ? ['hasn’t', 'it'] : ['haven’t', 'them'];
    if (n && !confirm(`${changes(n)} ${have} synced. Log out and discard ${them}?`)) return;
    await logOut();
  }
  /** After a wipe, in this tab or another (a logout, a revoked session): the login, nothing kept to boot again, nothing
   *  waiting, and no session-expired modal, nor a re-login it held, left over for the next login. */
  function loggedOut() {
    kept = false;
    outbox.reset(); // deleted with the rest of the database (offline.wipe)
    route = 'login';
    session.expired = false;
    waiting.splice(0).forEach((resolve) => resolve()); // each tries once more, and gets its 401 with no modal
  }
  onWiped(loggedOut);
  /** Logged in: loam, or first the walkthrough after the account while a step of it is still to do, on whichever
   *  device logs in. Its progress not read (a hiccup), loam opens as usual, and the next start asks again. */
  const progress = () => api.get<{ steps: Step[] }>('/walkthrough').then((w) => known(w.steps), () => []);
  async function enter(steps = progress()) {
    walkthrough = await steps;
    reopened = undefined;
    route = nextStep(walkthrough) ? 'walkthrough' : 'app';
  }
  /** Logged in (the login page, a first setup): what waited for the session goes out. */
  function loggedIn() {
    route = 'loading'; // the login or setup screen goes at once: a second Enter there would send its used code again
    void enter();
    lists();
    void outbox.flush();
  }
  let showUnsynced = $state(false);

  /** The tags and the agents' names the board shows and parses (#tags, @name). */
  function lists() {
    void tagStore.load().catch(() => {});
    void agentStore.load().catch(() => {});
  }

  /** The offline view's window, read whole: at once after a boot, else at most every few minutes. */
  const read = (r: Range) => (r.kind === 'goals' ? fetchGoals(r.horizon!, r.from, r.to) : fetchEvents(r.from!, r.to!).then(keptEvents));
  const sync = (now = false) => offline.sync(board.today(), read, now);

  async function boot() {
    try {
      const { setup_required } = await api.get<{ setup_required: boolean }>('/auth/state');
      if (setup_required) return void (route = 'setup');
      // A logout made offline ends its session on the server first, so the session is never read again.
      if (!(await endSession())) return void (route = 'login');
      const steps = progress(); // beside the session, not after it: a start waits for one round trip, as before
      await loadMe();
      outbox.fresh(); // its CSRF token just read: the outbox's first send needn't read it again
      await enter(steps);
      lists();
      // Your Inbox's count: everything that waits for you, from each of its lists.
      void integrations.load().catch(() => {}); // sources that need a look
      void gateway.loadOutbox().catch(() => {}); // what the gateway held
      void hookCalls.load().catch(() => {}); // a hook's calls for an agent
      void suggestions.load().catch(() => {}); // USER.md's suggestions waiting, User & Memory's badge too
      void unplanned.load().catch(() => {}); // work to plan
      void decisions.load().catch(() => {}); // contact decisions
      void needs.load().catch(() => {}); // what the knowledge jobs ask you
      void refusals.load().catch(() => {}); // writes refused for a level
      if (kept) {
        // what the kept view showed, from the server now
        void store.refresh();
        void events.refresh();
      }
      kept = false;
      void sync(true);
      void outbox.flush(); // what waited from before: at launch, or as the connection returns to a kept view
      offline.persist();
    } catch (err) {
      // No connection, and a session kept from before: the board opens on the kept view, "Offline · last synced".
      // No connection is status 0 (api.ts): no answer, a timeout, or a gateway's 5xx with loam stopped behind it.
      // Unless it was last synced 7 days ago or more: the login, as on a device that may be lost; checked again
      // on the kept view at each refresh, so one left open offline closes too.
      const view = err instanceof HttpError && err.status === 0 ? await adoptKept() : null;
      if (err instanceof HttpError && err.status === 401) route = 'login';
      else if (view === 'old') [route, kept] = ['login', false];
      else if (route === 'app' || view) {
        if (route !== 'app') lists(); // offline, the agents' names as last read, for @name in a capture
        [route, kept] = ['app', true];
      }
      else route = 'unreachable';
    }
  }

  // An old link (#/settings/integrations/3, #/daily/configure, #/reader/review, #/contacts/review/4) is replaced by its new
  // one before you see a page for it, so Back doesn't bounce off it.
  $effect(() => {
    const to = settingsRedirect(hash) ?? highlightsRedirect(hash) ?? contactsRedirect(hash);
    if (to) location.replace(to);
  });

  // A theme opens on the page you used last there: each section you reach is remembered as its theme's.
  $effect(() => navThemes.visit(sectionOf(hash)));

  // A session that expires with the palette open closes it, so it doesn't come back by itself after the next login.
  $effect(() => {
    if (session.expired) board.searching = false;
  });

  // Focus mode follows the hash, like every page: #/calendar is Day focus, #/calendar/week Week focus. On every
  // hashchange, not only when `hash` changes: showFocus sets board.focus ahead of its own hashchange, and a Back right
  // after it can deliver both events once the address is already back, with `hash` never seeming to move.
  function syncFocus() {
    const f = focusOf(location.hash);
    if (f === 'day' && location.hash !== focusHash('day')) location.replace(focusHash('day')); // #/calendar/xyz
    board.setFocus(f);
  }
  syncFocus();

  // Every page but the planner reads the server as it opens: opened offline, it says it needs a connection instead of
  // failing; the Reader is online-only. Decided as a page opens (or loam does), so a page already open
  // when the connection drops stays as it is; the connection's return opens it.
  let needsConnection = $state(false);
  $effect(() => {
    void [hash, route];
    untrack(() => (needsConnection = !connection.online && (!!page || hash.startsWith('#/settings'))));
  });
  $effect(() => {
    if (connection.online) needsConnection = false;
  });
  // The connection's return boots the kept view for real at once, before a write could go out without a CSRF token, and
  // sends what waited (the outbox reads a fresh token first).
  $effect(() => {
    if (connection.online) untrack(() => (kept ? reboot() : route === 'app' && void outbox.flush()));
  });

  /** "08:12" today, "Tue 24 Nov, 08:12" before: when the offline view's window was last read whole. */
  const synced = $derived.by(() => {
    if (!connection.synced) return '';
    const at = new Date(connection.synced).toISOString();
    return dateIn(at, board.tz) === board.today() ? timeIn(at, board.tz) : exact(at, board.tz);
  });

  // A filtered board says so even in the tab bar: "[#work] loam".
  $effect(() => {
    document.title = filter.active ? `[${filterLabel(filter.chips, filter.text, (k) => tagStore.display(k))}] loam` : 'loam';
  });

  /** "Offline · 3 changes waiting · last synced 08:12", then "Syncing 3…" as they go. Online, "3 changes
   *  waiting" while they wait and nothing is sending them (loam answering 5xx, or behind one that couldn't sync). */
  const changes = (n: number) => `${n} change${n === 1 ? '' : 's'}`;
  const banner = $derived.by(() => {
    const n = outbox.waiting.length;
    if (!connection.online) return ['Offline', n && `${changes(n)} waiting`, synced && `last synced ${synced}`].filter(Boolean).join(' · ');
    if (outbox.active) return outbox.replaying && n ? `Syncing ${n}…` : '';
    return n ? `${changes(n)} waiting` : '';
  });
  const unsynced = $derived(route === 'app' ? outbox.failed.length : 0);
  // The list closes with its last entry, so a later failure doesn't open it by itself.
  $effect(() => {
    if (!unsynced) showUnsynced = false;
  });

  function reauthenticated() {
    session.expired = false;
    waiting.splice(0).forEach((resolve) => resolve());
  }

  onMount(() => {
    void offline.get<number>('synced').then((at) => (connection.synced ??= at ?? null));
    // What was kept before this load, shown as it was made until the server has it. Before the boot, so the
    // board's first reads don't put the server's older copy over it.
    void outbox.restore().then((kept) => kept.forEach(({ entry, sent }) => store.resume(entry.goal, entry.local as Goal | null, sent)));
    if (resetToken !== null) route = 'reset'; // the reset ends every session, so the login comes after it
    else boot();
    // Before the board is shown a 401 just means "log in"; only an established session gets the modal.
    onUnauthorized(() => route !== 'app' ? Promise.resolve() : new Promise<void>((resolve) => {
      session.expired = true;
      waiting.push(resolve);
    }));
    const uninstall = install();
    // Ctrl/Cmd+K on every page: the lowest layer, so a page's own binding or an exclusive one above (a modal)
    // comes first. A dialog that holds the page (aria-modal: the session one, a confirmation) keeps it too.
    const unbindSearch = bind({
      search: () => {
        // staff-engineer: [aria-modal="true"] is how every dialog in loam says it holds the page. A <dialog> opened with
        // showModal() without the attribute, or a modal one left mounted while hidden, would slip past (or block) this.
        if (route !== 'app' || session.expired || document.querySelector('[aria-modal="true"]')) return false;
        board.searching = true;
      },
      // `?` on every page (docs/UI.md rule 20), as Help in the left bar or a phone's top right; never over a dialog, as search.
      help: () => {
        if (route !== 'app' || session.expired || document.querySelector('[aria-modal="true"]')) return false;
        board.help = true;
      },
    }, { priority: -1 });
    const onHash = () => {
      hash = location.hash;
      syncFocus();
    };
    const refresh = () => {
      if (route !== 'app' || session.expired) return;
      // A board left open offline (the installed app in recents) closes 7 days after the last sync, as a launch would.
      if (!connection.online && connection.synced && !shown(connection.synced, Date.now())) return void ([route, kept] = ['login', false]);
      if (kept) return reboot();
      void outbox.flush(); // as it comes to the front, and every minute while it is (every 30 s while anything waits)
      void sync();
      void store.refresh();
      void events.refresh();
      lists();
      void integrations.load().catch(() => {});
      void gateway.loadOutbox().catch(() => {});
      void hookCalls.load().catch(() => {});
      void suggestions.load().catch(() => {});
      void unplanned.load().catch(() => {});
      void decisions.load().catch(() => {});
      void needs.load().catch(() => {});
      void refusals.load().catch(() => {});
    };
    // Hidden: loam may be closed next, so Background Sync is asked for what waits.
    const onVisible = () => (document.visibilityState === 'visible' ? refresh() : outbox.hidden());
    const timer = setInterval(() => document.visibilityState === 'visible' && refresh(), 60_000);
    const goOnline = () => (connection.online = true) && refresh();
    const goOffline = () => (connection.online = false);
    window.addEventListener('hashchange', onHash);
    // A link to a page of loam opens here, not in a second window (lib/loamlinks).
    document.addEventListener('click', stayInLoam);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('online', goOnline);
    window.addEventListener('offline', goOffline);
    return () => {
      uninstall();
      unbindSearch();
      clearInterval(timer);
      window.removeEventListener('hashchange', onHash);
      document.removeEventListener('click', stayInLoam);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('online', goOnline);
      window.removeEventListener('offline', goOffline);
    };
  });
</script>

<!-- An update you asked for in Settings → About in the last hour (ADR 0070): loam may be down for it. -->
{#snippet updating()}
  {@const version = updateAsked()}
  {#if version}
    <p class="updating" id="update-running">If loam is updating to {version}, it’s back within minutes. The update’s log is on the computer loam runs on, in loam’s folder: <code>~/loam/update.log</code> by default. If loam doesn’t come back, run <code>~/loam/update.sh</code> there.</p>
  {/if}
{/snippet}

<!-- Always there, only its text changes, so a screen reader hears each change; polite, so "Syncing 3…" counting down
     doesn't interrupt. A live region without role="status": the toasts are the page's one status (specs find them so). -->
<div class="offline" class:online={connection.online} class:empty={!banner && !unsynced} aria-live="polite" aria-atomic="true">{banner}{#if unsynced}{banner ? ' · ' : ''}<button
    class="unsynced" onclick={() => (showUnsynced = true)}>Couldn’t sync ({unsynced})</button>{/if}</div>

{#if route === 'setup'}
  <Setup token={setupToken} onDone={loggedIn} onLogin={(n) => { notice = n; route = 'login'; }} />
{:else if route === 'login'}
  <AuthFrame title="Log in" sub={notice || (outbox.waiting.length ? `${changes(outbox.waiting.length)} will sync after you log in.` : 'Password and authenticator code.')}>
    <Login onSuccess={loggedIn} onForgot={() => { notice = ''; route = 'forgot'; }} />
  </AuthFrame>
{:else if route === 'forgot'}
  <AuthFrame title="Forgot your password?" sub="loam emails you a link to set a new one. You’ll need your authenticator or a recovery code too.">
    <ForgotPassword onBack={() => (route = 'login')} />
  </AuthFrame>
{:else if route === 'reset'}
  <AuthFrame title="Set a new password" sub="Every device is signed out after it, so you log in again with the new one.">
    <ResetPassword token={resetToken ?? ''} onDone={(n) => { notice = n; route = 'login'; }} onBack={() => { route = 'loading'; boot(); }} />
  </AuthFrame>
{:else if route === 'walkthrough'}
  <Walkthrough steps={walkthrough} start={reopened} onDone={() => (route = 'app')} onLogin={() => (route = 'login')} />
{:else if route === 'unreachable'}
  <AuthFrame title="Can’t reach loam" sub="The server didn’t answer. It may be restarting.">
    {@render updating()}
    <button class="btn" onclick={() => { route = 'loading'; boot(); }}>Try again</button>
  </AuthFrame>
{:else if route === 'app'}
  <div class="shell">
    <Sidebar {hash} />
    <div class="main">
      <ThemeBar {hash} />
      {#if needsConnection}
        <div class="away">
          <h1>Needs a connection</h1>
          <p>This page reads loam’s server as it opens. Horizons and Calendar show what was last synced.</p>
          {@render updating()}
          <!-- Logging out also deletes what this device keeps, which can't wait for a connection; the server
               hears of it at the next launch with one. -->
          {#if hash.startsWith('#/settings')}
            <button class="btn" onclick={logout}>Log out {session.username}</button>
          {/if}
        </div>
      {:else if hash.startsWith('#/settings')}
        <Settings {hash} onLogout={logout} returned={reopened} onReturned={() => (reopened = undefined)}
                  onWalkthrough={(steps, step) => ([walkthrough, reopened, route] = [steps, step, 'walkthrough'])} />
      {:else if ownSettings}
        <PageSettings page={ownSettings} />
      {:else if page}
        {#await page.load() then { default: Page }}<Page />{/await}
      {:else}
        <Board />
      {/if}
    </div>
  </div>
  <TabBar {hash} />
  {#if !page && !hash.startsWith('#/settings')}<PlannerActions />{/if}
  {#if board.help && !session.expired}<HelpOverlay />{/if}
  {#if session.expired}<SessionModal onSuccess={reauthenticated} waiting={outbox.waiting.length} />{/if}
  {#if showUnsynced && unsynced}<CouldntSync onClose={() => (showUnsynced = false)} />{/if}
{/if}

{#if route === 'app' && board.searching && !session.expired}<SearchPalette />{/if}

<Toasts />

<style>
  .shell { height: 100%; display: flex; }
  .main { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; }
  @media (max-width: 760px) { .main { padding-bottom: var(--tabbar-h); } }
  .away { margin: auto; padding: var(--s4); max-width: 40ch; text-align: center; color: var(--ink-3); }
  .updating { margin: 0 0 var(--s4); color: var(--ink-2); text-wrap: pretty; overflow-wrap: anywhere; }
  .updating code { font-family: var(--mono); }
  .away h1 { margin: 0 0 var(--s2); font-size: var(--fs-2xl); color: var(--ink); }
  .offline {
    position: fixed; top: 0; left: 0; right: 0; z-index: 90;
    padding: 6px var(--s4); text-align: center; font-size: var(--fs-sm); font-weight: 500;
    background: var(--danger); color: #fff;
  }
  .offline.online { background: var(--ink); color: var(--bg); }
  .offline.empty { padding: 0; }
  .unsynced { border: 0; padding: 0; background: none; color: inherit; font: inherit; text-decoration: underline; text-underline-offset: 2px; }
</style>
