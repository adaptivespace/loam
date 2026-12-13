<script lang="ts">
  // An API key, connected or replaced from the browser (loam.providers, ADR 0071, #74): a native modal <dialog> (the page
  // behind inert, Esc cancels), full screen on a phone. The key goes in a password field and is sent once, in the body of a
  // plain POST: loam checks it with the provider from its server first, then asks for the 6-digit code (lib/freshcode),
  // and the next send carries both. A key the provider refused is emptied from the field. Nothing here goes into a URL, a
  // toast or the browser's storage, and nothing shows the key again.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { FreshCode } from '../lib/freshcode.svelte';
  import type { Provider } from '../lib/providers';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';

  /** p: the provider's card. replacing: loam has a key already. onclose: the dialog closed; onconnected: the key is saved,
   *  so the cards are read again. */
  let { p, replacing, onclose, onconnected }: { p: Provider; replacing: boolean; onclose: () => void; onconnected: () => void } = $props();

  const STEPS = ['Your key', 'Done'];
  const uid = $props.id();
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let key = $state('');
  let said = $state(''); // why it wasn't saved, in the server's words
  let busy = $state(false);
  let done = $state(false);
  const gate = new FreshCode();

  onMount(() => dialog?.showModal());

  async function save(e: SubmitEvent) {
    e.preventDefault();
    [busy, said] = [true, ''];
    try {
      await api.post(`/providers/${p.kind}/connect`, gate.with({ key }));
      [key, done] = ['', true];
      gate.done();
      onconnected();
      await tick();
      heading?.focus();
    } catch (err) {
      if (gate.caught(err)) return;
      gate.done(); // a code isn't kept on the page: the next try asks for the one the authenticator shows then
      key = ''; // refused, or not taken: it's pasted again, never kept here
      said = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    } finally {
      busy = false;
    }
  }

  function close() {
    key = '';
    dialog?.close();
    onclose();
  }
</script>

<dialog bind:this={dialog} class="flow" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
  <header>
    <h2 id="{uid}-h">{replacing ? `Replace the ${p.label}` : `Connect an ${p.label}`}</h2>
    <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
  </header>
  <ol class="steps" aria-label="Steps">
    {#each STEPS as s, i (s)}<li class:done={i < +done} class:now={i === +done} aria-current={i === +done ? 'step' : undefined}>{s}</li>{/each}
  </ol>
  {#if !done}
    <p>Billed per use at Anthropic, not your Claude subscription. Agents on it run in Claude Code. Anthropic caps spending per
      workspace, not per key: make the key in a workspace you keep for loam, and set that workspace’s monthly spend limit in the
      Claude Console, under <a href="https://platform.claude.com/spending/spend-limits" target="_blank" rel="noopener noreferrer">Spend limits<Icon name="out" size={13} /></a>.
      It’s the cap on what they spend.</p>
    <p><a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noopener noreferrer">Make a key at console.anthropic.com<Icon name="out" size={13} /></a></p>
    {#if replacing}<p class="hint">Agents on it switch to the new key at their next run. This replaces loam’s copy; to revoke the old key, delete it at console.anthropic.com.</p>{/if}
    <form onsubmit={save}>
      <label class="field"><span>Your Anthropic API key</span>
        <input class="input mono" type="password" bind:value={key} autocomplete="new-password" spellcheck="false" autocapitalize="off" maxlength="8192"
          placeholder="sk-ant-api03-…" required />
      </label>
      <p class="hint">loam checks it with Anthropic before it saves anything. It’s never shown again, not even in part.</p>
      {#if said}<p class="error" role="alert">{said}</p>{/if}
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      <div class="row">
        <button type="button" class="btn quiet" onclick={close}>Cancel</button>
        <button class="btn primary" disabled={busy}>{busy ? 'Checking…' : gate.asked ? 'Save' : 'Check and save'}</button>
      </div>
    </form>
  {:else}
    <h3 tabindex="-1" bind:this={heading}>Connected</h3>
    <p role="status">Anthropic accepted the key. loam keeps it, encrypted.</p>
    <p>Pick it on an agent’s Profile, under Runs on. No monthly spend limit on its workspace yet? Set one in the Claude Console, under
      <a href="https://platform.claude.com/spending/spend-limits" target="_blank" rel="noopener noreferrer">Spend limits<Icon name="out" size={13} /></a>.</p>
    <div class="row end"><button type="button" class="btn primary" onclick={close}>Done</button></div>
  {/if}
</dialog>

<style>
  dialog.flow { width: min(100% - 2 * var(--s4), 560px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  dialog > * + * { margin-top: var(--s4); }
  header { display: flex; align-items: flex-start; gap: var(--s3); }
  h2 { flex: 1; margin: 6px 0 0; font-size: var(--fs-lg); font-weight: var(--title-weight); }
  h3 { margin: 0; font-size: var(--fs-md); font-weight: 600; outline: none; }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  a { color: var(--accent); display: inline-flex; align-items: center; gap: 4px; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  .steps { margin: 0; padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  .steps .done { text-decoration: line-through; }
  .steps .now { color: var(--accent); font-weight: 600; }
  form { display: grid; gap: var(--s4); }
  .field { display: grid; gap: 6px; }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .input { max-width: 480px; }
  .mono { font-family: var(--mono); }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .row.end { justify-content: flex-end; }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
