<script lang="ts">
  // Settings → About: the licence, and a link to the source of the version running, for whoever is logged in (AGPL-3.0
  // §13). The server says where (/me: LOAM_SOURCE_URL at the image's LOAM_REVISION, loam.config). Then updates (/release,
  // loam.releases, ADR 0069): on a release install, whether a newer release is out, the steps it needs by hand and the
  // command that updates, and the daily check's switch; on a checkout, that it follows main. What GitHub said is text
  // here, never HTML: Svelte's {…} escapes it, and the release's link is the server's own, made from LOAM_SOURCE_URL.
  // Copy puts the command on the clipboard as shown; where the browser has no clipboard for this page (plain http), it
  // selects the command instead, to copy by hand. One click in its place (ADR 0070) while the computer loam runs on looks
  // for updates and the newer release needs no step by hand: "Update to X", for the 6-digit code, asks that computer's
  // watcher, which says how it goes in a status line (text, as GitHub's). A refusal (the watcher stopped looking, or the
  // release changed meanwhile) reads About again, so the command takes the button's place. For an hour after the watcher
  // took a request, About says so, with the command and no button: loam can't tell how the update ended (a rollback
  // restores the data from before it), so the words hold whatever happened, and the status line says which.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { exact } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { session } from '../lib/session.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { remember } from '../lib/updating';
  import CodeField from './CodeField.svelte';
  import SettingsHead from './SettingsHead.svelte';

  type Newer = { version: string; url: string; steps: { version: string; steps: string[] }[] };
  type Update = { one_click: boolean; running: boolean; asked: string | null; asked_at: string | null; status: string | null; status_at: string | null };
  type Release = {
    release: boolean; repository: string | null; check: boolean; checked_at: string | null; error: string | null;
    ok_at: string | null; newer: Newer | null; update: Update; timezone: string;
  };

  // A commit as git shows it short; a release's tag as it is.
  const version = $derived(session.revision && /^[0-9a-f]{40}$/.test(session.revision) ? session.revision.slice(0, 7) : session.revision);

  let r = $state<Release | null>(null);
  let loadError = $state('');
  let error = $state('');
  let saving = $state(false);

  const UPDATE = '~/loam/update.sh';
  let command = $state<HTMLElement>();
  let asking = $state(false); // the 6-digit code's form, after "Update to X"
  let form = $state<HTMLFormElement>();
  const gate = new FreshCode(); // the code; after a wrong one, the server's words and the field focused again
  let askError = $state('');

  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');

  onMount(() => {
    api.get<Release>('/release').then((x) => (r = x), (err) => (loadError = words(err)));
  });

  async function copy() {
    try {
      await navigator.clipboard.writeText(UPDATE); // no clipboard (plain http): a TypeError, caught here
      toast('Update command copied');
    } catch {
      if (command) getSelection()?.selectAllChildren(command);
      toast('Couldn’t copy: the command is selected, copy it yourself', { tone: 'error' });
    }
  }

  async function open() {
    asking = true;
    await tick();
    form?.querySelector('input')?.focus();
  }

  function close() {
    [asking, askError] = [false, ''];
    gate.done();
  }

  async function ask(e: SubmitEvent) {
    e.preventDefault();
    const version = r?.newer?.version;
    if (!version) return;
    saving = true;
    askError = '';
    try {
      r = await api.post<Release>('/release/update', { version, code: gate.code });
      remember(version);
      close();
    } catch (err) {
      if (gate.caught(err)) return;
      if (err instanceof HttpError && err.status === 409) {
        toast(err.message, { tone: 'error' });
        close();
        r = await api.get<Release>('/release').catch(() => r);
      } else {
        askError = words(err);
      }
    } finally {
      saving = false;
    }
  }

  async function toggle(e: Event & { currentTarget: HTMLInputElement }) {
    const box = e.currentTarget;
    saving = true;
    error = '';
    try {
      r = await api.put<Release>('/release', { check: box.checked });
    } catch (err) {
      box.checked = !box.checked; // as it was: nothing was saved
      error = words(err);
    } finally {
      saving = false;
    }
  }
</script>

<section aria-labelledby="app-about-h">
  <SettingsHead id="app-about-h" title="About" lead="loam is free software: you may use, study, share and change it under the GNU Affero General Public License, version 3 or (at your option) any later version." />
  <p>
    {#if version}Version <code>{version}</code>. {/if}
    <a href={session.source} target="_blank" rel="noopener noreferrer">{version ? 'Source code of this version' : 'Source code'}</a>
  </p>

  <h2 id="app-updates-h">Updates</h2>
  {#if loadError}
    <p class="error" role="alert">Couldn’t load whether a newer release is out: {loadError}</p>
  {:else if r === null}
    <p class="muted">Loading…</p>
  {:else if !r.release}
    <p class="hint" id="app-checkout">This loam runs from a copy of the repository: it follows <code>main</code>, and <code>make deploy</code> updates it. It doesn’t check for releases.</p>
  {:else}
    {#if r.newer}
      <div class="notice newer">
        <p><strong>loam {r.newer.version} is out.</strong> <a href={r.newer.url} target="_blank" rel="noopener noreferrer">What’s new in {r.newer.version}</a></p>
        {#if r.newer.steps.length}
          <h3>Action needed</h3>
          <p>This update needs a terminal. Do these by hand, for each version after yours:</p>
          {#each r.newer.steps as v (v.version)}
            <p class="for">{v.version}</p>
            <ul>{#each v.steps as step, i (i)}<li>{step}</li>{/each}</ul>
          {/each}
        {/if}
        {#if r.update.running}
          <p id="app-update-running" role="status">The computer loam runs on took your update. loam restarts when it’s done, and is back within minutes. If the line below says it failed or was refused, its log is <code>~/loam/update.log</code> on that computer, and running the command below there tries again.</p>
        {:else if r.update.asked && r.update.asked_at}
          <p id="app-update-asked" role="status">You asked for loam {r.update.asked}, {exact(r.update.asked_at, r.timezone)}. The computer loam runs on starts it within 5 minutes; loam then restarts, and is back within minutes.</p>
        {/if}
        {#if r.update.one_click && !r.update.asked}
          {#if asking}
            <form class="ask" onsubmit={ask} bind:this={form}>
              <p>loam backs itself up first, then restarts on the new version.</p>
              <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />
              {#if askError}<p class="error" role="alert">{askError}</p>{/if}
              <div class="run">
                <button class="btn primary" disabled={saving}>{saving ? 'Asking…' : `Update to ${r.newer.version}`}</button>
                <button type="button" class="btn quiet" onclick={close}>Cancel</button>
              </div>
            </form>
          {:else}
            <button type="button" class="btn primary" onclick={open}>Update to {r.newer.version}</button>
          {/if}
        {:else if !r.update.one_click}
          <p>To update, run this on the computer loam runs on:</p>
          <div class="run"><pre class="command" bind:this={command}>{UPDATE}</pre><button type="button" class="btn quiet small" onclick={copy}>Copy</button></div>
        {/if}
      </div>
    {:else if r.check && r.repository && r.ok_at && !r.error}
      <p class="hint">This is the newest release. Checked {exact(r.ok_at, r.timezone)}.</p>
    {:else if r.check && r.repository && !r.checked_at}
      <p class="hint">loam checks for a newer release once a day; the first check runs within a minute of loam starting.</p>
    {/if}
    {#if r.check && r.repository && r.error && r.checked_at}
      <p class="notice warn" id="app-check-failed">
        The last check for a newer release failed, {exact(r.checked_at, r.timezone)}: {r.error}.
        {r.ok_at ? `It last worked ${exact(r.ok_at, r.timezone)}.` : 'It hasn’t worked yet.'}
      </p>
    {/if}
    {#if r.update.status && r.update.status_at}
      <p class="hint" id="app-update-status">The last update said, {exact(r.update.status_at, r.timezone)}: {r.update.status}</p>
    {/if}
    {#if r.repository}
      <label class="check"><input type="checkbox" checked={r.check} disabled={saving} onchange={toggle} aria-describedby="app-check-hint" /> Check for a newer release once a day</label>
      <p class="hint" id="app-check-hint">loam asks GitHub (<code>api.github.com</code>) which release of {r.repository} is the newest. GitHub sees this computer’s address, and nothing else of yours.</p>
      {#if error}<p class="error" role="alert">Not saved: {error}</p>{/if}
    {:else}
      <p class="hint">To update, run <code>{UPDATE}</code> on the computer loam runs on. loam doesn’t check for newer releases: its source, <code>LOAM_SOURCE_URL</code>, isn’t a repository on GitHub.</p>
    {/if}
  {/if}
</section>

<style>
  code { font: var(--fs-sm) var(--mono); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: var(--s6) 0 var(--s2); }
  h3 { font-size: var(--fs-md); font-weight: 600; margin: var(--s3) 0 var(--s1); }
  .newer { max-width: 640px; color: var(--ink); overflow-wrap: anywhere; }
  .newer p, .newer ul { margin: 0 0 var(--s2); }
  .for { font-weight: 600; }
  .run { display: flex; align-items: center; gap: var(--s2); }
  .ask { display: grid; gap: var(--s2); }
  .command { flex: 1; margin: 0; padding: var(--s2) var(--s3); background: var(--surface); border-radius: var(--radius); font: var(--fs-sm) var(--mono); white-space: pre-wrap; }
  .warn { max-width: 640px; margin: var(--s2) 0; overflow-wrap: anywhere; }
  .check { display: flex; align-items: center; gap: var(--s2); margin-top: var(--s4); min-height: 24px; }
  .hint { margin: var(--s1) 0 0; font-size: var(--fs-sm); color: var(--ink-3); max-width: 64ch; text-wrap: pretty; }
  .muted { color: var(--ink-3); }
  .error { margin: var(--s1) 0 0; color: var(--danger); font-size: var(--fs-sm); }
</style>
