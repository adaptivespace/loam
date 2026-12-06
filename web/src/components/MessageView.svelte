<script lang="ts">
  // A message, read: at #/messages/<id>, where a contact's history entry and a search hit open one. Laid out like
  // the Reader's article: who sent it, to whom, when, the subject, then its text, on warm paper in the serif. Yours only
  // (/ui/api). The text is someone else's: shown as text, never as markup, so nothing in it runs, loads or links by
  // itself. A message a contact links is kept with its text past its 30 days and after it's deleted at the provider;
  // `gone` says the copy is what's shown. Back returns where you came from (the contact), else to Contacts.
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { exact, stamp } from '../lib/format';
  import { messagePara, type ShownMessage } from '../lib/messages';
  import '../mockups/fonts';

  let hash = $state(location.hash);
  const id = $derived(hash.match(/^#\/messages\/(\d+)$/)?.[1] ?? null);
  let message = $state<ShownMessage | null>(null);
  let error = $state('');

  $effect(() => {
    const onHash = () => (hash = location.hash);
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  });
  $effect(() => {
    const want = id;
    message = null;
    error = '';
    if (!want) return void (error = 'No such message');
    api.get<ShownMessage>(`/messages/${want}`).then((m) => { if (want === id) message = m; })
      .catch((err) => { if (want === id) error = err instanceof HttpError ? err.message : 'Couldn’t open this message'; });
  });

  const back = () => (history.length > 1 ? history.back() : (location.hash = '#/contacts'));
  const when = (iso: string | null) => (iso ? stamp(iso, board.tz, board.now) : '');
</script>

<div class="page">
  <button class="back" onclick={back}>‹ Back</button>
  {#if error}
    <p class="muted" role="alert">{error}</p>
  {:else if !message}
    <p class="muted">Loading…</p>
  {:else}
    <article aria-labelledby="subject">
      <header>
        <h1 id="subject">{message.content.subject || '(no subject)'}</h1>
        <dl>
          <dt>From</dt><dd class="mono">{message.from}</dd>
          {#if message.to.length}<dt>To</dt><dd class="mono">{message.to.join(', ')}</dd>{/if}
          {#if message.cc.length}<dt>Cc</dt><dd class="mono">{message.cc.join(', ')}</dd>{/if}
          {#if message.date}<dt>Date</dt><dd><time datetime={message.date} title={exact(message.date, board.tz, board.now)}>{when(message.date)}</time></dd>{/if}
          <dt>In</dt><dd>{message.account}{message.resource ? ` · ${message.resource}` : ''}</dd>
        </dl>
        <p class="trust">{message.trust}</p>
        {#if message.gone}<p class="note">loam’s copy: the message is no longer in {message.account}, and loam keeps it while a contact’s history links it.</p>{/if}
      </header>
      {#if message.content.body !== null}
        <div class="text">{#each messagePara(message.content.body) as p, i (i)}<p>{p}</p>{/each}</div>
        {#if message.content.truncated}<p class="note">The rest of this message is too long to show here.</p>{/if}
      {:else}
        <p class="note">loam can’t get this message’s text now{message.content.snippet ? `; it begins: “${message.content.snippet}”` : ''}.</p>
      {/if}
      {#if message.attachments.length}
        <p class="note">Attachments, not kept in loam: {message.attachments.map((a) => a.name).join(', ')}</p>
      {/if}
    </article>
  {/if}
</div>

<style>
  .page { height: 100%; overflow: auto; background: var(--paper, var(--bg)); color: var(--paper-ink, var(--ink)); padding: var(--s5) var(--s4) var(--s7); }
  .back { border: 0; background: none; color: var(--accent); font: inherit; padding: 0; cursor: pointer; }
  article { max-width: 680px; margin: var(--s4) auto 0; }
  h1 { font-family: 'EB Garamond', Georgia, serif; font-size: 2rem; line-height: 1.2; font-weight: 500; margin: 0 0 var(--s3); overflow-wrap: anywhere; }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px var(--s3); margin: 0; font-size: var(--fs-sm); }
  dt { color: var(--ink-3); }
  dd { margin: 0; overflow-wrap: anywhere; }
  .mono { font-family: var(--mono); }
  .trust { font-size: var(--fs-xs); color: var(--ink-3); margin: var(--s3) 0 0; }
  .note { font-size: var(--fs-sm); color: var(--ink-2); font-style: italic; }
  .text { margin-top: var(--s5); font-family: 'EB Garamond', Georgia, serif; font-size: 1.2rem; line-height: 1.6; }
  .text p { margin: 0 0 1em; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
