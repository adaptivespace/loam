<script lang="ts">
  // The Reader's settings (ADR 0027; Settings → Reader before an earlier change), at #/reader/settings: its own mailbox, used
  // for nothing else. Each mail in its folder becomes a document in the Reader and is then deleted from the mailbox. A
  // new mailbox is only counted until you confirm that its mails may be imported and deleted; another server, user or folder asks again. The password is a secret's name, never
  // its value (scripts/reader-inbox.sh stores it). It's never a channel: no agent reads the mailbox, and nothing in it
  // wakes one; agents with Reading read the documents, as any in the library.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago, nextRun } from '../lib/format';
  import { checkSummary, type AccountCheck } from '../lib/gateway.svelte';
  import { asksAgain, INBOX_DEFAULTS, portFor, SECRET, type Inbox, type InboxConfig } from '../lib/readerinbox';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';
  import ReaderReview from './ReaderReview.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let inbox = $state<Inbox | null>(null);
  let loaded = $state(false);
  let form = $state<InboxConfig>({ ...INBOX_DEFAULTS });
  let secret = $state(SECRET);
  let busy = $state('');
  let removing = $state(false);
  const gate = new FreshCode(); // the 6-digit code, once a Set up or Save turned out to need one (ADR 0061)

  const again = $derived(asksAgain(inbox, form));
  const broken = $derived(!!inbox && ['failing', 'needs_attention'].includes(inbox.health));
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  function adopt(i: Inbox | null) {
    inbox = i;
    if (i) {
      form = { ...i.config };
      secret = i.secret_refs.imap_password ?? SECRET;
    }
  }

  const load = async () => adopt((await api.get<{ inbox: Inbox | null }>('/reading/inbox')).inbox);
  onMount(() => void load().catch(fail).finally(() => (loaded = true)));

  /** A run was started: wait for it (at most 30 s), then show what it found. */
  async function settle(i: Inbox) {
    adopt(i);
    for (let n = 0; n < 60 && inbox?.syncing; n++) {
      await new Promise((r) => setTimeout(r, 500));
      await load();
    }
  }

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

  const save = (e: SubmitEvent) => {
    e.preventDefault();
    void act('save', async () => {
      const config = { ...form, imap_host: form.imap_host.trim(), user: form.user.trim(), folder: form.folder.trim() };
      let saved: Inbox;
      try {
        saved = await api.put<Inbox>('/reading/inbox', gate.with({ config, secret_refs: { imap_password: secret.trim() } }));
      } catch (err) {
        if (gate.caught(err)) return;
        throw err;
      }
      gate.done();
      await settle(saved);
      toast('Saved');
    });
  };
  const test = () => act('test', async () => {
    const check = await api.post<AccountCheck>('/reading/inbox/test');
    toast(checkSummary(check), { tone: check.ok ? 'info' : 'error' });
  });
  const confirm = () => act('confirm', async () => {
    await settle(await api.post<Inbox>('/reading/inbox/confirm', { mailbox: inbox!.mailbox }));
  });
  const check = () => act('check', async () => {
    await api.post('/reading/inbox/sync');
    await load();
    if (inbox) await settle(inbox);
  });
  const remove = () => act('remove', async () => {
    await api.del('/reading/inbox');
    removing = false;
    adopt(null);
    form = { ...INBOX_DEFAULTS };
    secret = SECRET;
    toast('Removed the Reader’s mailbox; its documents stay in the Reader');
  });
  const setTls = (tls: InboxConfig['imap_tls']) => (form = { ...form, imap_tls: tls, imap_port: portFor(form.imap_port, tls) });
</script>

<div class="page">
  <SettingsHead title="Reader settings" lead="The Reader’s mailbox, for newsletters and used for nothing else. Each mail in it becomes a document in the Reader, and is then deleted from the mailbox.">
    {#if inbox}
      <button class="btn" onclick={test} disabled={!!busy} title="Log in and count the folder’s mails; nothing changes">{busy === 'test' ? 'Testing…' : 'Test'}</button>
      <button class="btn" onclick={check} disabled={!!busy || inbox.syncing}>{busy === 'check' || inbox.syncing ? 'Checking…' : 'Check mail'}</button>
    {/if}
  </SettingsHead>

  <p class="notice sources">Pages you save, feeds you follow and newsletters you get are added and managed in the Reader, under
    <a href="#/reader/sources">Sources</a>. Here is the Reader’s mailbox, where newsletters come to.</p>
  <ReaderReview />

  {#if !loaded}
    <p class="muted">Loading…</p>
  {:else}
    {#if inbox}
      <section class="state" aria-labelledby="state-h">
        <h2 id="state-h" class="sr-only">State</h2>
        {#if broken}
          <p class="notice danger" role="alert">The Reader’s mailbox isn’t working: {inbox.last_error ?? 'see why in its log'}.</p>
        {:else if inbox.state === 'confirm'}
          <div class="notice ask" role="status">
            <p><strong>{inbox.message}</strong>{#if inbox.counted_at} (counted {ago(inbox.counted_at)}){/if} Everything in <span class="mono">{inbox.config.folder}</span> of
              <span class="mono">{inbox.config.user}</span> at <span class="mono">{inbox.config.imap_host}</span> becomes a document, and is then deleted there,
              mail another client marked deleted too. Confirm only if this mailbox is the Reader’s own.</p>
            <button class="btn primary" onclick={confirm} disabled={!!busy}>{busy === 'confirm' ? 'Confirming…' : 'Import and delete them'}</button>
          </div>
        {:else}
          <p class="muted" role="status">{inbox.message}</p>
        {/if}
        {#if inbox.held}<p class="notice warn" role="status">{inbox.held}.</p>{/if}
        {#if inbox.last_success_at}<p class="hint">Last looked {ago(inbox.last_success_at)}{inbox.next_run_at ? `; ${nextRun(inbox.next_run_at)}` : ''}.</p>{/if}
      </section>
    {/if}

    <form class="form" onsubmit={save} aria-labelledby="inbox-h">
      <h2 id="inbox-h">Reader’s mailbox</h2>
      <div class="server">
        <label class="field"><span>Server</span><input class="input mono" bind:value={form.imap_host} required placeholder="imap.example.org" aria-label="IMAP server" autocomplete="off" spellcheck="false" /></label>
        <label class="field"><span>Port</span><input class="input" type="number" min="1" max="65535" bind:value={form.imap_port} required aria-label="IMAP port" /></label>
        <label class="field"><span>Security</span><select class="input" value={form.imap_tls} onchange={(e) => setTls(e.currentTarget.value as InboxConfig['imap_tls'])} aria-label="IMAP security">
          <option value="tls">TLS</option><option value="starttls">STARTTLS</option></select></label>
      </div>
      <label class="field"><span>User</span><input class="input mono" bind:value={form.user} required placeholder="reader@example.org" aria-label="User" autocomplete="off" spellcheck="false" />
        <span class="hint">The login, usually the mailbox’s address. Its mails go to the Reader only: send newsletters there, nothing else. Every mail in the folder comes in, mail another mail client marked deleted too.</span></label>
      <label class="field"><span>Folder</span><input class="input mono" bind:value={form.folder} required aria-label="Folder" autocomplete="off" spellcheck="false" /></label>
      <label class="field"><span>Secret: password</span><input class="input mono" bind:value={secret} required placeholder={SECRET} aria-label="Secret imap_password" autocomplete="off" spellcheck="false" />
        <span class="hint">The secret’s name in Infisical or .env, never its value: scripts/reader-inbox.sh stores the password as {SECRET}. TLS from the start, or STARTTLS; never plain text.</span></label>
      {#if again}<p class="hint warn">Another mailbox: loam counts its mails and asks you again before it imports and deletes any.</p>{/if}
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      <div class="actions"><button class="btn primary" disabled={!!busy}>{busy === 'save' ? 'Saving…' : inbox ? 'Save' : 'Set up'}</button></div>
    </form>

    {#if inbox?.failed_total}
      <section aria-labelledby="failed-h">
        <h2 id="failed-h">Mails that stayed</h2>
        <p class="sub">These couldn’t become documents, so they’re still in the mailbox. Take them out there; else loam tries again a day later.</p>
        <ul class="failed" aria-label="Mails that stayed">
          {#each inbox.failed as f, i (i)}
            <li><div class="line"><span class="subject">{f.subject || '(no subject)'}</span><span class="when">{ago(f.at)}</span></div>
              <div class="from mono">{f.sender ?? 'No sender'}</div><div class="why">{f.reason}</div></li>
          {/each}
        </ul>
        {#if inbox.failed_total > inbox.failed.length}<p class="hint">and {inbox.failed_total - inbox.failed.length} more</p>{/if}
      </section>
    {/if}

    {#if inbox}
      <section class="danger-zone">
        {#if removing}
          <span>Remove the Reader’s mailbox? The documents it brought stay in the Reader; mail still in the mailbox stays there.</span>
          <button class="btn quiet" onclick={() => (removing = false)}>Cancel</button>
          <button class="btn danger" onclick={remove} disabled={!!busy}>Remove</button>
        {:else}
          <button class="btn quiet danger" onclick={() => (removing = true)}><Icon name="trash" size={15} />Remove the Reader’s mailbox</button>
        {/if}
      </section>
    {/if}
  {/if}
</div>

<style>
  .sources { max-width: 70ch; }
  .page { display: flex; flex-direction: column; gap: var(--s6); }
  .page > :global(header.head) { margin-bottom: 0; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .sub { margin: var(--s1) 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .state { display: grid; gap: var(--s2); }
  .state p { margin: 0; }
  .ask { display: grid; gap: var(--s3); justify-items: start; }
  .ask p { margin: 0; }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .form { display: flex; flex-direction: column; gap: var(--s4); }
  .field { display: grid; gap: 6px; align-content: start; min-width: 0; }
  .field > span:first-child { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .input { width: 100%; max-width: 420px; }
  .server { display: grid; grid-template-columns: minmax(0, 1fr) 88px 120px; gap: var(--s3); max-width: 420px; }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); max-width: 420px; }
  .warn { color: var(--warn); }
  .actions { display: flex; gap: var(--s2); }
  .failed { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .failed li { display: grid; gap: 2px; padding: var(--s3) 0; border-bottom: 1px solid var(--line); min-width: 0; }
  .line { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: baseline; }
  .subject { font-weight: 600; overflow-wrap: anywhere; }
  .when { font-size: var(--fs-xs); color: var(--ink-3); }
  .from { color: var(--ink-2); }
  .why { color: var(--danger); }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 480px) {
    .server { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .server > :first-child { grid-column: 1 / -1; }
  }
</style>
