<script lang="ts">
  // Settings → Backups (loam.backups), and Setup's Backups item opened in the walkthrough's frame
  // (`step`, Walkthrough.svelte) while the last backup didn't work. Where loam backs itself up every night, how the last
  // one went, when it runs and how many it keeps, the one command that puts one back, and .env: no backup holds its key,
  // so it's kept safe beside them. With no backup folder mounted, it says so, and how one is set.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { exact, fileSize } from '../lib/format';
  import { installGuide } from '../lib/session.svelte';
  import SettingsHead from './SettingsHead.svelte';

  /** step: opened from Setup's checklist; onDone goes back there, onLogin when the session ended meanwhile (a 401). */
  let { step }: { step?: { onDone: () => void; onLogin: () => void } } = $props();

  type Last = { at: string; file: string | null; size: number | null; error: string | null };
  type Backups = { folder: string | null; mounted: boolean; at: string; keep: number; timezone: string; backups: string[]; last: Last | null };

  let b = $state<Backups | null>(null);
  let at = $state('');
  let keep = $state(14);
  let loadError = $state('');
  let error = $state('');
  let saved = $state('');
  let saving = $state(false);

  function words(err: unknown): string {
    if (err instanceof HttpError && err.status === 401) step?.onLogin();
    return err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
  }
  const show = (x: Backups) => ([b, at, keep] = [x, x.at, x.keep]);

  onMount(() => {
    api.get<Backups>('/backups').then(show, (err) => (loadError = words(err)));
  });

  async function save(e: SubmitEvent) {
    e.preventDefault();
    saving = true;
    error = saved = '';
    try {
      show(await api.put<Backups>('/backups', { at, keep }));
      saved = `Saved: every night at ${at}, the last ${keep} kept.`;
    } catch (err) {
      error = words(err);
    } finally {
      saving = false;
    }
  }

  /** A path as the shell takes it: in single quotes when it holds anything but the plain characters. */
  const quoted = (path: string) => (/^[\w@%+=:,./~-]+$/.test(path) ? path : `'${path.replaceAll("'", `'\\''`)}'`);
  // The copy loam recorded making, never just the newest name in the folder: others may write there (1777 on Linux).
  // On a new computer it's the empty first backup: "or name any other backup" below is for that.
  const made = $derived(b?.last?.file ?? null);
</script>

{#snippet body()}
  {#if loadError}
    <p class="error" role="alert">Couldn’t load the backups: {loadError}</p>
  {:else if b === null}
    <p class="muted">Loading…</p>
  {:else if !b.mounted}
    <p class="notice" id="backups-none">
      <strong>No backup folder is set, so loam can’t back itself up.</strong> loam copies your data every night into a folder on
      the computer it runs on, <code>LOAM_BACKUP_DIR</code> in loam’s <code>.env</code>. On a quick install, <code>install.sh</code>
      asks for it: if <code>.env</code> has none, add a line such as <code>LOAM_BACKUP_DIR='/home/you/loam-backups'</code> there and
      run <code>bash install.sh</code> again. From a copy of the repository, set it in <code>.env</code> the same way, or keep
      <code>scripts/backup.sh</code> on a schedule of yours: loam doesn’t see those backups.
    </p>
    <p class="hint"><a href={installGuide('backups-and-restore')} target="_blank" rel="noopener noreferrer">Backups and restore, in the install guide</a></p>
  {:else}
    <dl>
      <dt>Folder</dt>
      <dd>{#if b.folder}<span class="mono">{b.folder}</span>, on the computer loam runs on{:else}The folder mounted at <span class="mono">/backups</span> in loam’s container{/if}</dd>
      <dt>Last backup</dt>
      <dd>
        {#if !b.last}
          None yet: the first is taken within a minute of loam starting.
        {:else if b.last.error}
          <span class="failed">Failed</span>, {exact(b.last.at, b.timezone)}: <span id="backups-error">{b.last.error}.</span>
        {:else}
          Worked, {exact(b.last.at, b.timezone)}: <span class="mono">{b.last.file}</span>, checked{b.last.size === null ? '' : `, ${fileSize(b.last.size)}`}.
        {/if}
      </dd>
      <dt>Kept</dt>
      <dd>{b.backups.length} of loam’s backups are in the folder, the newest {b.keep} kept.</dd>
    </dl>

    <form onsubmit={save}>
      <div class="fields">
        <label class="field"><span>Every night at</span>
          <input class="input" type="time" required bind:value={at} oninput={() => (error = saved = '')} aria-describedby="backups-at-hint" />
        </label>
        <label class="field"><span>Backups to keep</span>
          <input class="input" type="number" min="1" max="365" required bind:value={keep} oninput={() => (error = saved = '')} />
        </label>
      </div>
      <p class="hint" id="backups-at-hint">In loam’s timezone, {b.timezone}. Each night’s backup is a new file; once there are more, the oldest of loam’s own go. Nothing else in the folder is touched.</p>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <button class="btn primary" disabled={saving || (at === b.at && keep === b.keep)}>{saving ? 'Saving…' : 'Save'}</button>
      <p class="hint" role="status">{saved}</p>
    </form>

    <h2>Putting one back</h2>
    <p class="hint">
      On the computer loam runs on, <code>update.sh</code> in loam’s folder (<code>~/loam</code> unless you chose another) puts back a
      backup and the attachments beside it, after asking. Everything written since that backup is replaced, notes kept in loam too.
      {#if made && b.folder}The last backup loam made:{/if}
    </p>
    {#if made && b.folder}<pre class="mono command">~/loam/update.sh --restore {quoted(`${b.folder}/${made}`)}</pre>{/if}
    <p class="hint">Or name any other backup in the folder. From a copy of the repository, <code>scripts/restore.sh</code> lists them to pick from.</p>
  {/if}

  <p class="notice key">
    <strong>Keep <code>.env</code> safe beside your backups.</strong> It’s in loam’s folder, and holds loam’s key,
    <code>LOAM_TOTP_KEY</code>, which no backup has: without it, a restored loam can’t read your authenticator, the secrets in
    Settings → Secrets or the logins it holds. Copy both somewhere off this computer too, such as a second disk.
  </p>
{/snippet}

{#if step}
  {@render body()}
  <div class="row"><button class="btn primary" onclick={step.onDone}>Back to Setup</button></div>
{:else}
  <section aria-labelledby="backups-h">
    <SettingsHead id="backups-h" title="Backups" lead="A copy of your data every night, the database, the notes kept in loam and the files attached to goals and chats, into a folder on the computer loam runs on." />
    {@render body()}
  </section>
{/if}

<style>
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s2) var(--s4); margin: 0 0 var(--s5); max-width: 640px; }
  dt { color: var(--ink-3); }
  dd { margin: 0; overflow-wrap: anywhere; }
  .mono { font: var(--fs-sm) var(--mono); }
  .failed { color: var(--danger); font-weight: 600; }
  form { display: grid; gap: var(--s3); justify-items: start; max-width: 480px; margin-bottom: var(--s6); }
  .fields { display: flex; flex-wrap: wrap; gap: var(--s3); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s1); }
  .command { margin: var(--s2) 0 var(--s5); padding: var(--s2) var(--s3); background: var(--hover); border-radius: var(--radius); white-space: pre-wrap; overflow-wrap: anywhere; max-width: 640px; }
  .notice { max-width: 640px; overflow-wrap: anywhere; }
  .key { margin-top: var(--s5); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); max-width: 64ch; text-wrap: pretty; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .row { display: flex; justify-content: flex-end; margin-top: var(--s5); }
  @media (max-width: 699px) {
    dl { grid-template-columns: minmax(0, 1fr); gap: 2px; }
    dd + dt { margin-top: var(--s2); }
  }
</style>
