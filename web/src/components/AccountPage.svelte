<script lang="ts">
  // One channel account: its connector, name and credentials (by SecretStore reference: the page never sees a
  // value), its type, which sets the ceiling (yours: read, an agent's own: send, shared: you choose), its level (ADR 0066),
  // the resources its connector discovers, and who has a grant on it. Grants themselves are set on each agent's page.
  // Below, the latest messages that came in, each with the label loam gave it (§2), and "Make a task from this": a
  // goal you author, which is how someone else's text becomes a request. An email account has its servers,
  // TLS, the addresses it sends as, how far back to sync and what proves your mail is yours; folders are picked below.
  // An Outlook.com account signs in with Microsoft instead: its address and your app registration's client id,
  // Microsoft's servers, no secrets; scripts/outlook-mail-login.sh signs loam in. A Mattermost account has its
  // server and its token by reference; channels are picked below like folders.
  import { onDestroy, onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { LEVEL_NAMES, SOURCE_LEVELS, type Agent, type Level, type SourceLevel } from '../lib/agents';
  import { board, focusOf } from '../lib/board.svelte';
  import { ago, periodLabel } from '../lib/format';
  import {
    checkSummary, EMAIL, EMAIL_DEFAULTS, emailSettings, gateway, LEVELS, MATTERMOST, OUTLOOK, PORTS, PROVENANCE_LABELS, TYPE_LABELS, words,
    type Account, type AccountCheck, type AccountType, type EmailAuth, type EmailConfig, type InboundMessage, type MattermostConfig, type Tls,
  } from '../lib/gateway.svelte';
  import type { Goal } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { FreshCode } from '../lib/freshcode.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  // `message`: one to show and mark (a search hit), even if it's older than the latest.
  let { id, message }: { id: number | 'new'; message?: number } = $props();
  let item = $state<Account | null>(null);
  let agents = $state<Agent[]>([]);
  let messages = $state<InboundMessage[]>([]);
  const RECENT = 20;
  let busy = $state('');
  let confirming = $state(false);

  let connector = $state('');
  let name = $state('');
  let type = $state<AccountType>('yours');
  let agentId = $state<number | null>(null);
  let level = $state<SourceLevel>('restricted'); // a new account's, whatever its type (ADR 0066)
  let ceiling = $state<Level>('read');
  let refs = $state<Record<string, string>>({});
  let mail = $state<EmailConfig>({ ...EMAIL_DEFAULTS }); // an email account's settings
  let addresses = $state('');
  let receivedBy = $state('');
  let server = $state(''); // a Mattermost account's

  const isNew = $derived(id === 'new');
  const TYPE_HINTS: Record<AccountType, string> = {
    yours: 'One of your own accounts; agents may only read it, nothing is ever sent from it.',
    agent: 'It belongs to exactly one agent, which may send from it.',
    shared: 'A team or bot account; you choose how far grants may go.',
  };
  const fields = $derived(gateway.connectors.find((c) => c.connector === (item?.connector ?? connector))?.secret_fields ?? []);
  const isEmail = $derived((item?.connector ?? connector) === EMAIL);
  const isMattermost = $derived((item?.connector ?? connector) === MATTERMOST);
  const sends = $derived(type !== 'yours' && !!mail.smtp_host?.trim());
  const outlook = $derived(mail.auth === 'microsoft');
  const fixed = $derived(type === 'yours' ? 'read' : type === 'agent' ? 'send' : null);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  function adopt(a: Account) {
    item = a;
    name = a.name;
    type = a.type;
    agentId = a.agent_id;
    level = a.level;
    ceiling = a.ceiling;
    refs = { ...a.secret_refs };
    if (a.connector === EMAIL) {
      mail = { ...EMAIL_DEFAULTS, ...(a.config as Partial<EmailConfig>) };
      addresses = mail.addresses.join(', ');
      receivedBy = mail.received_by.join(', ');
    }
    if (a.connector === MATTERMOST) server = (a.config as Partial<MattermostConfig>).url ?? '';
  }

  // A port still at the other mode's usual number follows the mode: 993 ↔ 143, 465 ↔ 587.
  function setTls(which: 'imap' | 'smtp', tls: Tls) {
    const port = `${which}_port` as const;
    if (mail[port] === PORTS[which][tls === 'tls' ? 'starttls' : 'tls']) mail[port] = PORTS[which][tls];
    mail[`${which}_tls`] = tls;
  }

  // Outlook.com: Microsoft's servers, sending on unless it's one of yours. Back to a password: servers to fill in.
  function setAuth(auth: EmailAuth) {
    mail = auth === 'microsoft' ? { ...mail, ...OUTLOOK, auth, smtp_host: type === 'yours' ? null : OUTLOOK.smtp_host }
      : { ...mail, auth, client_id: null, imap_host: '', smtp_host: null };
  }

  /** The connection as saved: an email account's settings and references, or the connector's secret references. */
  function connection(): { config?: EmailConfig | MattermostConfig; secret_refs: Record<string, string> } {
    if (isMattermost) return { config: { url: server.trim() }, secret_refs: { token: (refs.token ?? '').trim() } };
    if (!isEmail) return { secret_refs: refs };
    return emailSettings({ ...mail, addresses: words(addresses), received_by: words(receivedBy) }, refs, type);
  }

  // A load still on its way when you leave is for a page no longer shown. It reads the id once, as `id` follows the
  // route even after the page is gone. Neither its failure nor a delete then takes you to the Channels list from where
  // you went.
  let gone = false;
  onDestroy(() => (gone = true));
  onMount(async () => {
    const at = id; // the account shown when it began
    try {
      await gateway.loadAccounts();
      agents = (await api.get<{ agents: Agent[] }>('/agents')).agents;
      if (at === 'new') connector = gateway.connectors[0]?.connector ?? '';
      else {
        adopt(await api.get<Account>(`/accounts/${at}`));
        await loadMessages();
      }
    } catch (err) {
      if (gone) return;
      fail(err);
      location.hash = '#/settings/channels';
    }
  });

  // A new type takes its defaults, as loam does, but for the level: only a change of its own moves it.
  function setType(t: AccountType) {
    type = t;
    if (t !== 'agent') agentId = null;
  }

  async function run(what: string, fn: () => Promise<void>) {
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

  const gate = new FreshCode(); // the 6-digit code, once a Create or Save turned out to need one (ADR 0061)
  const policy = () => ({ name: name.trim(), type, level, ...(type === 'agent' ? { agent_id: agentId } : {}), ...(fixed ? {} : { ceiling }) });

  function submit(e: SubmitEvent) {
    e.preventDefault();
    void run('save', async () => {
      try {
        await save();
      } catch (err) {
        if (!gate.caught(err)) throw err;
      }
    });
  }

  async function save() {
    if (isNew) {
      const made = await api.post<Account>('/accounts', gate.with({ connector, ...policy(), ...connection() }));
      gate.done();
      // Its page opens, even once you've left (`gone`): it's there you go on with what you made.
      location.hash = `#/settings/channels/${made.id}`;
      return;
    }
    // Only what changed: a new reference or setting checks the connection again.
    const { config, secret_refs } = connection();
    const changed = {
      ...(JSON.stringify(secret_refs) !== JSON.stringify(item!.secret_refs) ? { secret_refs } : {}),
      ...(config && JSON.stringify(config) !== JSON.stringify(item!.config) ? { config } : {}),
    };
    adopt(await api.patch<Account>(`/accounts/${item!.id}`, gate.with({ ...policy(), ...changed })));
    gate.done();
    toast('Saved');
  }

  const toggle = () => run('enable', async () => {
    adopt(await api.patch<Account>(`/accounts/${item!.id}`, { enabled: !item!.enabled }));
  });
  const discover = () => run('discover', async () => {
    await api.post(`/integrations/${item!.id}/discover`);
    adopt(await api.get<Account>(`/accounts/${item!.id}`));
  });
  let loaded = $state(false); // the latest have come once: only then is it known whether `message` is among them
  const loadMessages = async () => {
    messages = (await api.get<{ messages: InboundMessage[] }>(`/accounts/${item!.id}/messages?limit=${RECENT}`)).messages;
    loaded = true;
  };
  // The one a search opened, when it's older than the latest: fetched once per message, and kept above them across a
  // Sync now (a gone one says so once).
  let older = $state<InboundMessage | null>(null);
  let asked = 0;
  const shown = $derived(older && !messages.some((m) => m.id === older!.id) ? [older, ...messages] : messages);
  $effect(() => {
    if (!message || !item || !loaded || asked === message || messages.some((m) => m.id === message)) return;
    asked = message;
    api.get<InboundMessage>(`/accounts/${item.id}/messages/${message}`)
      .then((m) => (older = m))
      .catch(() => toast('That message is gone: loam keeps messages for 30 days', { tone: 'error' }));
  });
  /** The message a search opened: in view, marked. */
  function found(node: HTMLElement, mine: boolean) {
    const show = (yes: boolean) => yes && node.scrollIntoView({ block: 'center' });
    show(mine);
    return { update: show };
  }
  const test = () => run('test', async () => {
    const check = await api.post<AccountCheck>(`/integrations/${item!.id}/test`);
    toast(checkSummary(check), { tone: check.ok ? 'info' : 'error' });
  });
  // Which resources sync: an email account's inbox until you pick more (Junk, Trash and Sent are mail too).
  const setSynced = (id: number, synced: boolean) => run(`sync-${id}`, async () => {
    await api.patch(`/integrations/${item!.id}/sources/${id}`, { visible: synced });
    adopt(await api.get<Account>(`/accounts/${item!.id}`));
  });
  // Sync now starts a run; the page waits for it (at most 30 s) and shows what came in.
  const syncNow = () => run('sync', async () => {
    await api.post(`/integrations/${item!.id}/sync`);
    for (let i = 0; i < 60 && (await api.get<{ syncing: boolean }>(`/integrations/${item!.id}`)).syncing; i++) await new Promise((r) => setTimeout(r, 500));
    adopt(await api.get<Account>(`/accounts/${item!.id}`));
    await loadMessages();
  });
  const makeTask = (m: InboundMessage) => run(`task-${m.id}`, async () => {
    const goal = await api.post<Goal>(`/messages/${m.id}/task`);
    toast(`Added “${goal.title}” to ${periodLabel('day', goal.period_start)}`, {
      action: { label: 'Open', run: () => { if (!focusOf(location.hash)) location.hash = '#/'; board.goTo('day', goal.period_start); board.details = goal.id; } },
    });
  });
  const remove = () => run('delete', async () => {
    await api.del(`/accounts/${item!.id}`);
    toast(`Deleted ${item!.name}`);
    if (!gone) location.hash = '#/settings/channels';
  });
</script>

<div class="page">
  {#if !isNew && !item}
    <SettingsHead title="Account" parent={{ href: '#/settings/channels', label: 'Channels' }} />
    <p class="muted">Loading…</p>
  {:else}
    <SettingsHead title={item ? item.name : 'New account'} parent={{ href: '#/settings/channels', label: 'Channels' }}
      lead={item ? [item.connector, item.channel, item.read_only_by && `read-only enforced by ${item.read_only_by}`].filter(Boolean).join(' · ') : 'An account your agents may reach the outside world through, once you grant it on their pages.'}>
      {#snippet meta()}{#if item}<span class="status" class:off={!item.enabled}>{item.enabled ? 'On' : 'Switched off'}</span>{/if}{/snippet}
      {#if item}
        <button class="btn" onclick={test} disabled={!!busy} title="Check that its secrets are in the secret store">{busy === 'test' ? 'Testing…' : 'Test'}</button>
        <button class="btn" onclick={toggle} disabled={!!busy}>{item.enabled ? 'Switch off' : 'Switch on'}</button>
      {/if}
    </SettingsHead>
    {#if item && !item.enabled}<p class="notice" role="status">Switched off: nothing is sent from it, and agents’ messages through it are refused.</p>{/if}

    <form class="form" onsubmit={submit} aria-labelledby="account-h">
      <h2 id="account-h">Account</h2>
      {#if isNew}
        <label class="field"><span>Connector</span>
          <select class="input" bind:value={connector} aria-label="Connector">{#each gateway.connectors as c (c.connector)}<option value={c.connector}>{c.connector} ({c.channel})</option>{/each}</select></label>
      {/if}
      <label class="field"><span>Name</span><input class="input" bind:value={name} maxlength="60" required placeholder="owner@private" aria-label="Name" /></label>
      <fieldset class="field"><legend>Type</legend>
        <div class="types">
          {#each Object.entries(TYPE_LABELS) as [value, label] (value)}
            <label class="radio"><input type="radio" name="type" checked={type === value} onchange={() => setType(value as AccountType)} />
              <span><span class="label-text">{label}</span><span class="hint">{TYPE_HINTS[value as AccountType]}</span></span></label>
          {/each}
        </div>
      </fieldset>
      {#if type === 'agent'}
        <label class="field"><span>Belongs to</span>
          <select class="input" bind:value={agentId} aria-label="Belongs to" required>
            <option value={null} disabled>Pick an agent</option>{#each agents as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
          </select></label>
      {/if}
      <div class="pair">
        <label class="field"><span>Level</span>
          <select class="input" bind:value={level} aria-label="Level">{#each SOURCE_LEVELS as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}</select>
          <span class="hint">Private: only you read it. Restricted: sensitive, but others may read it. Standard: not sensitive. A run that has read a Restricted or Private account sends messages only to you and writes only to Restricted or Private places. A new account starts Restricted, whatever its type; changing its level takes the 6-digit code.</span></label>
        <label class="field"><span>Ceiling</span>
          {#if fixed}
            <input class="input" value={fixed} disabled aria-label="Ceiling" />
          {:else}
            <select class="input" bind:value={ceiling} aria-label="Ceiling">{#each LEVELS as l (l)}<option value={l}>{l}</option>{/each}</select>
          {/if}
          <span class="hint">The most any grant on it can do; a grant above it is refused.</span></label>
      </div>
      {#if isEmail}
        <label class="field"><span>Sign-in</span>
          <select class="input" value={mail.auth} onchange={(e) => setAuth(e.currentTarget.value as EmailAuth)} aria-label="Sign-in">
            <option value="password">Password, from the secret store</option><option value="microsoft">Microsoft (Outlook.com)</option></select></label>
        {#if outlook}
        <fieldset class="group"><legend>Outlook.com</legend>
          <label class="field"><span>Address</span><input class="input mono" bind:value={addresses} required placeholder="assistant@outlook.com" aria-label="Address" autocomplete="off" spellcheck="false" />
            <span class="hint">The mailbox loam signs in as{type === 'yours' ? '' : ', and sends from'}.</span></label>
          <label class="field"><span>Application (client) id</span><input class="input mono" bind:value={mail.client_id} required placeholder="00001111-aaaa-2222-bbbb-3333cccc4444" aria-label="Application (client) id" autocomplete="off" spellcheck="false" />
            <span class="hint">Your app registration’s, from its Overview in the Entra admin center (docs/OPERATIONS.md I8). Not a secret.</span></label>
          {#if type !== 'yours'}
            <label class="synced"><input type="checkbox" checked={!!mail.smtp_host} onchange={(e) => (mail.smtp_host = e.currentTarget.checked ? OUTLOOK.smtp_host : null)} /> Sends from it (SMTP), only through loam, after its rules</label>
          {/if}
          <span class="hint">On Microsoft’s servers, {OUTLOOK.imap_host} and {OUTLOOK.smtp_host}. loam holds the Microsoft login itself, never an agent: scripts/outlook-mail-login.sh signs it in once you’ve created the account.</span>
        </fieldset>
        {:else}
        <fieldset class="group"><legend>Incoming mail (IMAP)</legend>
          <div class="server">
            <label class="field"><span>Server</span><input class="input mono" bind:value={mail.imap_host} required placeholder="imap.example.net" aria-label="IMAP server" autocomplete="off" spellcheck="false" /></label>
            <label class="field"><span>Port</span><input class="input" type="number" min="1" max="65535" bind:value={mail.imap_port} required aria-label="IMAP port" /></label>
            <label class="field"><span>Security</span><select class="input" value={mail.imap_tls} onchange={(e) => setTls('imap', e.currentTarget.value as Tls)} aria-label="IMAP security">
              <option value="tls">TLS</option><option value="starttls">STARTTLS</option></select></label>
          </div>
          <div class="pair">
            {#if mail.imap_username != null}<!-- Settings → Setup's: the login is config, not a secret (ADR 0062) -->
              <label class="field"><span>Login</span><input class="input mono" bind:value={mail.imap_username} required aria-label="Login" autocomplete="off" spellcheck="false" /></label>
            {:else}
              <label class="field"><span>Secret: login</span><input class="input mono" bind:value={refs.imap_username} required placeholder="MAIL_ASSISTANT_USERNAME" aria-label="Secret imap_username" autocomplete="off" spellcheck="false" /></label>
            {/if}
            <label class="field"><span>Secret: password</span><input class="input mono" bind:value={refs.imap_password} required placeholder="MAIL_ASSISTANT_PASSWORD" aria-label="Secret imap_password" autocomplete="off" spellcheck="false" /></label>
          </div>
          <span class="hint">Secrets are names of secrets in Infisical or .env, never values (scripts/mail-login.sh stores them). Plain text is never used: TLS from the start, or STARTTLS.</span>
        </fieldset>
        <fieldset class="group"><legend>Outgoing mail (SMTP)</legend>
          {#if type === 'yours'}
            <p class="hint">None: nothing is ever sent from your own accounts.</p>
          {:else}
            <div class="server">
              <label class="field"><span>Server</span><input class="input mono" bind:value={mail.smtp_host} placeholder="none: it only reads" aria-label="SMTP server" autocomplete="off" spellcheck="false" /></label>
              <label class="field"><span>Port</span><input class="input" type="number" min="1" max="65535" bind:value={mail.smtp_port} aria-label="SMTP port" disabled={!mail.smtp_host?.trim()} /></label>
              <label class="field"><span>Security</span><select class="input" value={mail.smtp_tls} onchange={(e) => setTls('smtp', e.currentTarget.value as Tls)} aria-label="SMTP security" disabled={!mail.smtp_host?.trim()}>
                <option value="tls">TLS</option><option value="starttls">STARTTLS</option></select></label>
            </div>
            {#if sends}
              <label class="field"><span>Sends as</span><input class="input mono" bind:value={addresses} required placeholder="assistant@example.net" aria-label="Sends as" autocomplete="off" spellcheck="false" />
                <span class="hint">The From address; more, separated by commas, are also its own.</span></label>
              <div class="pair">
                <label class="field"><span>Secret: login</span><input class="input mono" bind:value={refs.smtp_username} required placeholder="MAIL_ASSISTANT_USERNAME" aria-label="Secret smtp_username" autocomplete="off" spellcheck="false" /></label>
                <label class="field"><span>Secret: password</span><input class="input mono" bind:value={refs.smtp_password} required placeholder="MAIL_ASSISTANT_PASSWORD" aria-label="Secret smtp_password" autocomplete="off" spellcheck="false" /></label>
              </div>
            {/if}
            <span class="hint">Only through loam, after its rules: an agent never holds this login. Nothing goes to a Sent folder; loam’s log is the record.</span>
          {/if}
        </fieldset>
        {/if}
        <label class="field"><span>Sync the last</span>
          <span class="days"><input class="input" type="number" min="1" max="365" bind:value={mail.sync_days} required aria-label="Days to sync" /> days</span></label>
        <details class="how proof">
          <summary>Proof that mail is from you</summary>
          <p class="hint">loam labels mail <em>You</em> only when DMARC passes for your address: it checks DKIM itself. Optionally, for SPF and your server’s own verdict:</p>
          <label class="field"><span>Your server’s authserv-id</span><input class="input mono" bind:value={mail.authserv_id} placeholder="mx.example.net" aria-label="Authserv-id" autocomplete="off" spellcheck="false" />
            <span class="hint">The first word of the Authentication-Results header your receiving server adds. Only a server that removes others claiming it should be trusted.</span></label>
          <label class="field"><span>Your receiving servers</span><input class="input mono" bind:value={receivedBy} placeholder="mx1.example.net, mx2.example.net" aria-label="Receiving servers" autocomplete="off" spellcheck="false" />
            <span class="hint">The host after “by” in the Received header where mail enters it: loam checks SPF for the address recorded there.</span></label>
        </details>
      {:else if isMattermost}
        <label class="field"><span>Server</span><input class="input mono" bind:value={server} required placeholder="https://most.example.org" aria-label="Server" autocomplete="off" spellcheck="false" />
          <span class="hint">Its address, https. loam reads its direct messages every minute, and the channels you tick below.</span></label>
        <label class="field"><span>Secret: token</span><input class="input mono" bind:value={refs.token} required placeholder="MATTERMOST_ASSISTANT_TOKEN" aria-label="Secret token" autocomplete="off" spellcheck="false" />
          <span class="hint">The token’s name in Infisical or .env, never its value (scripts/mattermost-token.sh stores it): a bot’s for an agent’s own account, your personal access token for one of yours. A token can post, so only loam keeps it to reading; only loam’s rules send from it.</span></label>
      {:else}
        {#each fields as f (f)}
          <label class="field"><span>Secret: {f}</span><input class="input mono" bind:value={refs[f]} required placeholder="ASSISTANT_MAIL_PASSWORD" aria-label="Secret {f}" autocomplete="off" spellcheck="false" />
            <span class="hint">The secret’s name in Infisical or .env, never its value.</span></label>
        {/each}
      {/if}
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      <div class="actions">
        <button class="btn primary" disabled={!!busy || !name.trim() || (type === 'agent' && agentId === null)}>{isNew ? 'Create' : 'Save'}</button>
        {#if isNew}<a class="btn quiet" href="#/settings/channels">Cancel</a>{/if}
      </div>
    </form>

    {#if item}
      <section aria-labelledby="resources-h">
        <div class="head"><h2 id="resources-h">Resources</h2><button class="btn" onclick={discover} disabled={!!busy}>Discover</button></div>
        <p class="sub">The folders, teams and channels on it: only those synced bring messages in. A grant can be narrowed to some of them.</p>
        {#if item.resources.length}
          <ul class="plain">{#each item.resources as r (r.id)}
            <li><label class="synced"><input type="checkbox" checked={r.synced} disabled={!!busy} onchange={(e) => setSynced(r.id, e.currentTarget.checked)} />{r.name}</label></li>
          {/each}</ul>
        {:else}<p class="muted">None found yet.</p>{/if}
      </section>
      <section aria-labelledby="messages-h">
        <div class="head"><h2 id="messages-h">Messages</h2>
          {#if item.enabled}<button class="btn" onclick={syncNow} disabled={!!busy}>{busy === 'sync' ? 'Syncing…' : 'Sync now'}</button>{/if}</div>
        <p class="sub">The latest that came in, with who sent them as far as loam can prove it. Only yours wake an agent.</p>
        {#if shown.length}
          <ul class="messages" aria-label="Messages">
            {#each shown as m (m.id)}
              <li class:found={m.id === message} aria-current={m.id === message ? 'true' : undefined} use:found={m.id === message}>
                <span class="prov p-{m.provenance}" title={m.evidence ? `${m.trust} (${m.evidence})` : m.trust}>{PROVENANCE_LABELS[m.provenance]}</span>
                <div class="msg">
                  <div class="line"><span class="from">{m.from || 'No sender'}</span><span class="when">{m.resource}{m.date ? ` · ${ago(m.date)}` : ''}</span></div>
                  <div class="subject">{m.content.subject || '(no subject)'}</div>
                  {#if m.content.snippet}<div class="snippet">{m.content.snippet}</div>{/if}
                </div>
                <button class="btn quiet small task" onclick={() => makeTask(m)} disabled={!!busy}>Make a task from this</button>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="muted">{item.enabled ? 'Nothing yet.' : 'Nothing yet: switch it on to sync.'}</p>
        {/if}
        <details class="how">
          <summary>How this works</summary>
          <p><strong>You</strong>: the channel proved it’s from one of your addresses (Settings → Addresses). <strong>Known</strong>: from one of your contacts or an address on an agent’s allowlist. <strong>Unknown</strong>: anyone else, and anyone using your address without that proof. Only a message from you can wake an agent: one that mentions it, or arrives on its own account, if it may read the message. Everything else is data agents may read with a grant, never instructions. To act on it, make a task from it: then the request is yours.</p>
          <p>loam keeps messages for 30 days; they stay in the mailbox or channel, and reading them changes nothing there.</p>
        </details>
      </section>
      <section aria-labelledby="access-h">
        <h2 id="access-h">Who has access</h2>
        <p class="sub">Grants are set on each agent’s Access tab; an agent can do the lower of its grant and this account’s ceiling.</p>
        {#if item.grants.length}
          <ul class="plain">{#each item.grants as g (g.agent_id)}<li><a href="#/settings/agents/{g.agent_id}/access">{g.agent}</a><span class="muted">{g.effective ?? 'nothing'}{g.resources ? ` · ${g.resources.length} resource${g.resources.length === 1 ? '' : 's'}` : ''}</span></li>{/each}</ul>
        {:else}
          <p class="muted">No agent has a grant on it.</p>
        {/if}
      </section>
      <section class="danger-zone">
        {#if confirming}
          <span>Delete {item.name} for good? Its resources, synced messages and held drafts go; grants on it grant nothing from now on.</span>
          <button class="btn quiet" onclick={() => (confirming = false)}>Cancel</button>
          <button class="btn danger" onclick={remove} disabled={!!busy}>Delete {item.name}</button>
        {:else}
          <button class="btn quiet danger" onclick={() => (confirming = true)}><Icon name="trash" size={15} />Delete account</button>
        {/if}
      </section>
    {/if}
  {/if}
</div>

<style>
  .page { display: flex; flex-direction: column; gap: var(--s7); }
  .page > :global(header.head) { margin-bottom: 0; }
  .page > .notice { margin-top: calc(-1 * var(--s6)); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .sub { margin: var(--s1) 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .status { display: inline-flex; align-items: center; gap: 6px; height: 22px; padding: 0 var(--s2); border: 1px solid var(--line-strong); border-radius: 11px; font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); }
  .status::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }
  .status.off::before { background: none; box-shadow: inset 0 0 0 1.5px var(--ink-3); }
  .form { display: flex; flex-direction: column; gap: var(--s4); }
  .field { display: grid; gap: 6px; align-content: start; border: 0; margin: 0; padding: 0; min-width: 0; }
  .field > span:first-child, legend { padding: 0; font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  legend { margin-bottom: 6px; }
  .input { width: 100%; max-width: 420px; }
  .mono { font-family: var(--mono); }
  .pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4); max-width: 420px; }
  .types { display: grid; gap: var(--s2); }
  .group { display: grid; gap: var(--s3); max-width: 420px; margin: 0; padding: var(--s3) 0 0; border: 0; border-top: 1px solid var(--line); min-width: 0; }
  .group > legend { padding: 0; margin: 0 0 var(--s1); font-weight: 600; color: var(--ink); font-size: var(--fs-sm); }
  .group > .hint, .proof .hint { max-width: 420px; }
  .server { display: grid; grid-template-columns: minmax(0, 1fr) 88px 120px; gap: var(--s3); max-width: 420px; }
  .days { display: flex; align-items: center; gap: var(--s2); font-size: var(--fs-sm); color: var(--ink-2); }
  .days .input { width: 88px; }
  .proof > .field, .proof > p { margin-top: var(--s3); }
  .synced { display: flex; align-items: center; gap: var(--s2); cursor: pointer; }
  .synced input { accent-color: var(--accent); }
  .radio { display: flex; align-items: flex-start; gap: var(--s2); cursor: pointer; }
  .radio input { margin: 3px 0 0; accent-color: var(--accent); }
  .radio > span { display: grid; }
  .label-text { color: var(--ink); }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); }
  .actions { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .actions .btn { text-decoration: none; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .plain { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .plain li { display: flex; align-items: center; gap: var(--s2); min-height: 40px; border-bottom: 1px solid var(--line); }
  .plain a { color: var(--accent); font-weight: 600; }
  .messages { list-style: none; margin: 0 0 var(--s3); padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .messages li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: var(--s2) var(--s3); align-items: start; padding: var(--s3) 0; border-bottom: 1px solid var(--line); }
  .prov { width: 72px; height: 22px; display: inline-grid; place-items: center; border: 1px solid var(--line-strong); border-radius: 11px; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-2); }
  .p-owner { border-color: var(--accent); color: var(--accent); }
  .p-unknown { border-style: dashed; color: var(--ink-3); }
  .msg { display: grid; gap: 2px; min-width: 0; }
  .line { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: baseline; }
  .from { font-family: var(--mono); overflow-wrap: anywhere; color: var(--ink); }
  .when { font-size: var(--fs-xs); color: var(--ink-3); }
  .subject { font-weight: 600; overflow-wrap: anywhere; }
  .messages li.found { background: var(--accent-soft); box-shadow: -8px 0 0 var(--accent-soft), 8px 0 0 var(--accent-soft); }
  .snippet { color: var(--ink-2); overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 480px) {
    .pair { grid-template-columns: minmax(0, 1fr); }
    .server { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .server > :first-child { grid-column: 1 / -1; }
    .messages li { grid-template-columns: auto minmax(0, 1fr); }
    .task { grid-column: 2; justify-self: start; }
  }
</style>
