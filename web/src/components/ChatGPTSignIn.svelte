<script lang="ts">
  // ChatGPT, signed in from the browser (loam.providers, ADR 0071): a native modal <dialog> (the page behind inert, Esc
  // cancels), full screen on a phone. First the setting OpenAI needs, then Get a code, which asks for the 6-digit code once
  // the server says so (signing in decides whose account your agents' work goes to: lib/freshcode); then the code to type
  // at OpenAI, large, with Copy, a link that opens auth.openai.com in a new tab and its 15 minutes counting down, while the
  // page asks loam whether it was entered as often as loam says (loam asks OpenAI at most once per OpenAI's interval).
  // Asking pauses while the tab is hidden and goes on at once when it's back; a reload resumes the sign-in this session
  // started (GET …/sign-in). Cancel and Esc drop it on the server. The login loam holds keeps working until the new one is
  // saved. The code typed at OpenAI is shown and copied, never kept: nothing here goes into a URL or the browser's storage.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { countdown } from '../lib/providers';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';

  /** replacing: loam holds a login already (Sign in again). onclose: the dialog closed; onconnected: the new login is
   *  saved, so the cards are read again. */
  let { replacing, onclose, onconnected }: { replacing: boolean; onclose: () => void; onconnected: () => void } = $props();

  type Pending = { user_code: string; verify_url: string; expires_at: string; poll_after_s: number };
  type Poll = { state: 'waiting' | 'connected' | 'expired' | 'failed'; message?: string; poll_after_s?: number };
  const STEPS = ['Turn on device code sign-in', 'Type a code at OpenAI', 'Done'];
  const uid = $props.id();
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let primary = $state<HTMLButtonElement>();
  let step = $state<'loading' | 'start' | 'refused' | 'wait' | 'over' | 'done'>('loading');
  let pending = $state<Pending | null>(null);
  let said = $state(''); // why the sign-in didn't start or ended, in words
  let busy = $state(false);
  let now = $state(Date.now());
  const gate = new FreshCode();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const at = $derived(step === 'wait' || step === 'over' ? 1 : step === 'done' ? 2 : 0);
  const host = $derived(pending ? new URL(pending.verify_url).host : '');

  onMount(() => {
    dialog?.showModal();
    api.get<{ pending: Pending | null }>('/providers/chatgpt/sign-in').then((r) => (r.pending ? waitFor(r.pending) : (step = 'start')), () => (step = 'start'));
    const ticking = setInterval(() => (now = Date.now()), 1000);
    const back = () => void (document.visibilityState === 'visible' && step === 'wait' && later(0));
    document.addEventListener('visibilitychange', back);
    return () => {
      clearTimeout(timer);
      clearInterval(ticking);
      document.removeEventListener('visibilitychange', back);
    };
  });

  // Each new step puts the focus on its heading, so a screen reader says where it is and Tab goes on from there; the
  // first, on Get a code, so Enter starts.
  $effect(() => {
    void step;
    if (step !== 'loading') void tick().then(() => (step === 'start' ? primary : heading)?.focus());
  });

  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');

  function waitFor(p: Pending) {
    [pending, step] = [p, 'wait'];
    later(p.poll_after_s);
  }

  function later(seconds: number) {
    clearTimeout(timer);
    timer = setTimeout(poll, seconds * 1000);
  }

  async function poll() {
    if (step !== 'wait' || document.visibilityState === 'hidden') return; // asked again when the tab is back
    try {
      const r = await api.post<Poll>('/providers/chatgpt/sign-in/poll');
      if (step !== 'wait') return;
      if (r.state === 'waiting') return later(r.poll_after_s ?? 5);
      if (r.state === 'connected') {
        step = 'done';
        return onconnected();
      }
      [said, step] = [r.message ?? '', 'over'];
    } catch (err) {
      if (step !== 'wait') return;
      if (err instanceof HttpError && err.status === 404) {
        [said, step] = ['This sign-in isn’t waiting any more: loam restarted, or it ended in another tab. Nothing changed.', 'over'];
      } else later(5); // loam out of reach for a moment: ask again
    }
  }

  async function start(e: SubmitEvent) {
    e.preventDefault();
    [busy, said] = [true, ''];
    try {
      waitFor(await api.post<Pending>('/providers/chatgpt/sign-in', gate.with({})));
      gate.done();
    } catch (err) {
      if (gate.caught(err)) return;
      gate.done(); // a code isn't kept on the page: the next try asks for the one the authenticator shows then
      [said, step] = [words(err), err instanceof HttpError && err.code === 'provider_refused' ? 'refused' : 'start'];
    } finally {
      busy = false;
    }
  }

  function again() {
    [said, pending, step] = ['', null, 'start'];
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(pending!.user_code); // no clipboard (plain http): a TypeError, caught here
      toast('Code copied');
    } catch {
      toast('Couldn’t copy: type the code as it shows', { tone: 'error' });
    }
  }

  function close() {
    clearTimeout(timer);
    if (step === 'wait') {
      api.del('/providers/chatgpt/sign-in').catch(() => {}); // only loam's own wait: nothing at OpenAI to undo
      toast('Sign-in cancelled. Nothing changed.');
    }
    dialog?.close();
    onclose();
  }
</script>

<dialog bind:this={dialog} class="flow" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
  <header>
    <h2 id="{uid}-h">{replacing ? 'Sign in to ChatGPT again' : 'Connect your ChatGPT subscription'}</h2>
    <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
  </header>
  <ol class="steps" aria-label="Steps">
    {#each STEPS as s, i (s)}<li class:done={i < at} class:now={i === at} aria-current={i === at ? 'step' : undefined}>{s}</li>{/each}
  </ol>

  {#if step === 'loading'}
    <p class="hint" role="status">Loading…</p>
  {:else if step === 'start'}
    <p>loam signs in to your ChatGPT account with a one-time code you type at OpenAI. It then keeps the login and renews it on its own.</p>
    <p class="notice warn"><strong>Before you start:</strong> in ChatGPT → Settings → Security, turn on device code sign-in for Codex. OpenAI refuses the code without it.
      <a href="https://chatgpt.com" target="_blank" rel="noopener noreferrer">Open chatgpt.com</a></p>
    {#if replacing}<p class="hint">The login loam has now keeps working until the new one is saved. Sign in with another account to move your agents to its plan.</p>{/if}
    <form onsubmit={start}>
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      {#if said}<p class="error" role="alert">{said}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" onclick={close}>Cancel</button>
        <button class="btn primary" disabled={busy} bind:this={primary}>{busy ? 'Asking OpenAI…' : 'Get a code'}</button>
      </div>
    </form>
  {:else if step === 'refused'}
    <h3 tabindex="-1" bind:this={heading}>OpenAI didn’t start the sign-in</h3>
    <p class="error" role="alert">{said}</p>
    <div class="row">
      <button type="button" class="btn quiet" onclick={close}>Cancel</button>
      <button type="button" class="btn primary" onclick={again}>Try again</button>
    </div>
  {:else if step === 'wait' && pending}
    <h3 tabindex="-1" bind:this={heading}>Type this code at OpenAI</h3>
    <div class="bigcode">
      <output aria-label="Your one-time code">{pending.user_code}</output>
      <button type="button" class="btn" onclick={copy}>Copy</button>
    </div>
    <a class="btn primary open" href={pending.verify_url} target="_blank" rel="noopener noreferrer">Open {host}<Icon name="out" size={15} /></a>
    <ol class="numbered">
      <li>Sign in there with the ChatGPT account whose plan your agents should use.</li>
      <li>Type the code above.</li>
      <li>Come back here: this page updates by itself.</li>
    </ol>
    <p class="waiting" role="status"><span class="dot" aria-hidden="true"></span>Waiting for you at OpenAI.</p>
    <p class="hint">The code expires in <time class="mono">{countdown(Date.parse(pending.expires_at) - now)}</time>. You can type it on another device: it works anywhere.</p>
    <div class="row"><button type="button" class="btn quiet" onclick={close}>Cancel</button></div>
  {:else if step === 'over'}
    <h3 tabindex="-1" bind:this={heading}>No new login</h3>
    <p class="error" role="alert">{said}</p>
    <div class="row">
      <button type="button" class="btn quiet" onclick={close}>Cancel</button>
      <button type="button" class="btn primary" onclick={again}>Get a new code</button>
    </div>
  {:else if step === 'done'}
    <h3 tabindex="-1" bind:this={heading}>Connected to ChatGPT</h3>
    <p role="status">loam keeps the login, encrypted, and renews it on its own. Agents on Codex or OpenCode run on it.</p>
    <p class="notice">Agents with Shell on ChatGPT can read your ChatGPT conversation history: give Shell only to agents you’d trust with it.</p>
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
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  .steps { margin: 0; padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: var(--s1) var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  .steps .done { text-decoration: line-through; }
  .steps .now { color: var(--accent); font-weight: 600; }
  form { display: grid; gap: var(--s4); }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .notice a { color: inherit; font-weight: 600; text-underline-offset: 2px; }
  .bigcode { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; padding: var(--s4); border: 1px solid var(--line); border-radius: var(--radius);
    background: var(--surface); }
  .bigcode output { font: 600 var(--fs-2xl) / 1.2 var(--mono); letter-spacing: 0.15em; color: var(--ink); overflow-wrap: anywhere; }
  .open { width: fit-content; text-decoration: none; }
  .open:hover { color: var(--accent-ink); }
  .numbered { margin: 0; padding-left: 20px; display: grid; gap: var(--s1); }
  .waiting { display: flex; align-items: center; gap: var(--s2); color: var(--ink-2); }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--ink-3); animation: pulse 1s ease-in-out infinite alternate; flex: none; }
  @keyframes pulse { to { opacity: 0.35; } }
  .mono { font-family: var(--mono); color: var(--ink); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .row.end { justify-content: flex-end; }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
    .open { width: 100%; }
  }
  @media (prefers-reduced-motion: reduce) { .dot { animation: none; opacity: 0.6; } }
</style>
