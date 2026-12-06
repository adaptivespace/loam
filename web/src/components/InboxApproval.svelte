<script lang="ts">
  // One held message or GitHub write in your Inbox (the gateway's hold; a GitHub write's, ADR 0063).
  // First, in a sentence, what the agent wants ("Assistant wants to comment on … as you"), then exactly what would go out,
  // raw and never rendered, every invisible or direction-changing character as its code (lib/gateway `reveal`: a message's
  // subject, body and recipients too), what it means, and why loam held it. Send and Allow once send exactly that;
  // Discard and Refuse drop it, after asking when it may be being sent (a crash may leave it so). Allow always… opens what it changes first, marked wider, with the
  // 6-digit code it always takes and why, in place; Allow once of a kind whose every Allow takes the code
  // (github_act's CODE_KINDS: `github.code`, the server's sentence) asks for it the same way before it posts. The server
  // stays the judge: a code it refuses, or one it asks for after all, shows its words at the field. What loam sends to
  // GitHub (the kind's template, the request, its JSON) is in a fold. While everything is stopped, nothing here is sent or
  // allowed; Discard and Refuse still work. The Inbox's keys reach `toPrimary` (a) and `drop` (x): no key alone sends or
  // allows anything (security the easy path): a only moves the focus to Send or Allow once (or to the code's field
  // while it's open), and Enter or a click there does it.
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { ago } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { APPROVAL_STAYS, codeNote, gateway, kindWords, reveal, shownAction, shownReview, type Draft } from '../lib/gateway.svelte';
  import { wants } from '../lib/inbox';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';

  let { d }: { d: Draft } = $props();
  const gate = new FreshCode();
  let open = $state<'once' | 'always' | null>(null); // the code's place, for Allow once or Allow always
  let busy = $state(false);
  let confirming = $state(false);
  const g = $derived(d.github);
  const said = $derived(wants(d));
  const stopped = $derived(!!gateway.stopped);
  const STOPPED = 'Everything agents send is stopped: Settings → Approval rules turns it back on';
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  async function send(what: 'once' | 'always') {
    if (busy) return;
    busy = true;
    try {
      await api.post(`/outbox/${d.id}/send`, gate.with(what === 'always' ? { always: true } : {}));
      open = null;
      gate.done();
      toast(what === 'always' ? `Allowed always: ${g!.words} on ${g!.repo} by ${d.agent}` : g ? `Posted on ${d.to[0]}` : `Sent to ${d.to.join(', ')}`);
    } catch (err) {
      if (gate.caught(err)) open = what; // a code it wants, or one it refused: its words at the field
      else fail(err);
    } finally {
      busy = false;
      await gateway.loadOutbox().catch(fail);
    }
  }

  /** Allow always…: what it changes, and the code it takes, before anything is sent. */
  function always() {
    if (stopped || !g) return;
    open = 'always';
    [gate.asked, gate.code] = [`This lets ${d.agent} post as you without asking, so loam checks it’s really you: it needs the 6-digit code your authenticator app shows now.`, ''];
  }

  let primaryButton = $state<HTMLButtonElement>();
  let codeBox = $state<HTMLElement>();

  /** a: the focus to Send or Allow once, or to the code's field while it's open; false where there's none to go to
   *  (stopped, being sent). Never sends: Enter or a click does. */
  export function toPrimary(): boolean {
    const to = open ? codeBox?.querySelector<HTMLElement>('input') : primaryButton;
    if (!to || (to instanceof HTMLButtonElement && to.disabled)) return false;
    to.focus();
    return true;
  }

  /** Send, or Allow once: at once, unless its kind takes the code, which is asked for first. */
  function primary() {
    if (stopped || busy || d.status === 'sending') return;
    if (g?.code && open !== 'once') {
      open = 'once';
      [gate.asked, gate.code] = [g.code, ''];
      return;
    }
    void send('once');
  }

  /** Discard or Refuse: after asking, when it may be being sent. */
  export function drop() {
    if (busy) return;
    if (d.status === 'sending') return void (confirming = true);
    void discard();
  }

  async function discard() {
    confirming = false;
    busy = true;
    try {
      await api.post(`/outbox/${d.id}/discard`, {});
      toast(g ? 'Refused: nothing was posted' : 'Discarded: nothing was sent');
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
      await gateway.loadOutbox().catch(fail);
    }
  }

  function cancel() {
    open = null;
    gate.done();
  }
</script>

<!-- The row itself, which the Inbox's keys focus (never Send or Allow once: a stray Enter after j, k or x sends nothing),
     named by what it asks. -->
<div class="what decision" role="group" aria-label={said} tabindex="-1" data-row-focus>
  <span class="kind approve">Approve</span>
  <span class="title">{said}</span>
  <time class="age" datetime={d.created_at}>{ago(d.created_at, board.now)}</time>
  {#if g}
    {@const shown = shownAction(g)}
    {@const review = shownReview(g)}
    {#if shown.title !== null}<p>Title: <span class="raw mono">{shown.title}</span></p>{/if}
    {#if shown.labels.length}
      <ul class="labels" aria-label="Labels">{#each shown.labels as label, i (i)}<li><code class="raw mono">{label}</code></li>{/each}</ul>
    {/if}
    {#if g.kind === 'comment' || g.kind === 'issue' || (review && d.body)}<pre class="quote">{reveal(d.body)}</pre>{/if}
    {#if g.content_text !== null}<p>The file’s text:</p><pre class="quote">{reveal(g.content_text)}</pre>{/if}
    {#if review}
      {#if !d.body}<p class="why">No text: only its event{review.comments.length ? ' and its line comments' : ''}.</p>{/if}
      {#if review.comments.length}
        <ol class="lines" aria-label="Line comments">
          {#each review.comments as c, i (i)}<li><code class="raw mono">{c.where}</code><pre class="quote">{c.body}</pre></li>{/each}
        </ol>
      {/if}
      <p class="why">Of commit {#if review.commitUrl}<a class="mono" href={review.commitUrl} target="_blank" rel="noopener noreferrer">{review.commit}</a>{:else}<code class="mono">{review.commit}</code>{/if} against <code class="raw mono">{review.base}</code>: the head when it was held. Allowing it checks it still is, and refuses it if the pull request has moved.</p>
      {#if g.event === 'APPROVE'}<p class="notice" role="note">{APPROVAL_STAYS}</p>{/if}
    {/if}
    <p class="means">It posts under your name on <a href={g.url} target="_blank" rel="noopener noreferrer">{d.to[0]}</a>, and nothing on GitHub says an agent wrote it. Allow once posts exactly this; Refuse drops it. <a href="#/settings/agents/{d.agent_id}/rights">What {d.agent} can do</a></p>
  {:else}
    {#if d.subject}<p class="subject raw">{reveal(d.subject)}</p>{/if}
    <pre class="quote">{reveal(d.body)}</pre>
    {#if d.has_html}<p class="why">Goes with an HTML version of this text, which loam rendered (the daily briefing).</p>{/if}
    <p class="means">Send sends exactly this, from {d.account ?? 'a deleted account'}; Discard drops it. <a href="#/settings/agents/{d.agent_id}/rights">What {d.agent} can do</a></p>
  {/if}
  <p class="why"><span class="held">Waiting because</span> {d.reason}</p>
  {#if g?.allowed_always}<p class="notice" role="note">Allowed always, but held because of what its text holds (above): Allow once to post it, or Refuse it.</p>{/if}
  {#if g?.code && open !== 'once'}<p class="notice" role="note">{codeNote(g)}</p>{/if}
  {#if g?.may_have_posted}<p class="notice danger" role="status">It may have posted already: GitHub didn’t answer for sure ({d.error}). Look on GitHub before you allow it again.</p>
  {:else if d.error}<p class="notice danger" role="status">The last {g ? 'try' : 'Send'} failed: {d.error}</p>{/if}
  {#if g}
    {@const shown = shownAction(g)}
    <!-- Open from the start for a general write (a file committed, a write loam has no words for): its JSON, a commit's
         message too, is what goes out. -->
    <details class="sent" open={g.kind === 'api'}>
      <summary>What loam sends to GitHub</summary>
      <p>Kind: {kindWords(g)} <code class="mono">{g.template}</code></p>
      {#if shown.request}<p>Request: <code class="raw mono">{shown.request}</code></p>{/if}
      {#if shown.json !== null}<pre class="quote">{shown.json}</pre>{/if}
      <p>Through {d.account ?? 'a deleted account'}. Once refused, its words still count as asked for an hour: {d.agent} asking the same again is refused as a duplicate, so it has to ask in other words.</p>
    </details>
  {/if}
</div>
<div class="choices" role="group" aria-label="Decide: {said}">
  {#if d.status === 'sending'}
    <span class="muted">Being {g ? 'posted' : 'sent'}…</span>
  {:else if !open}
    <button class="btn primary" bind:this={primaryButton} aria-keyshortcuts="a" title={stopped ? STOPPED : `${g ? 'Allow once' : 'Send'} (a goes here, Enter ${g ? 'allows' : 'sends'})`}
            disabled={busy || stopped} onclick={primary}>{g ? 'Allow once' : 'Send'}</button>
    {#if g}<button class="btn" aria-expanded={false} title={stopped ? STOPPED : `Let ${d.agent} ${g.words} on ${g.repo} without asking you: shows what it changes first`}
                   disabled={busy || stopped} onclick={always}>Allow always…</button>{/if}
  {/if}
  <button class="btn quiet" aria-keyshortcuts="x" title="{g ? 'Refuse' : 'Discard'} (x)" disabled={busy} onclick={drop}>{g ? 'Refuse' : 'Discard'}</button>
</div>
{#if open && g}
  <div class="consequence" bind:this={codeBox} role="group" aria-label={open === 'always' ? 'Allow always: what changes' : 'Allow once with your code'}>
    {#if open === 'always'}
      <p class="head">Allow always: what changes <span class="wider">Wider</span></p>
      <ul>
        <li class="widens">From now on, {d.agent} may {g.words} on {g.repo} without asking you, this one included{#if g.covers}: {g.covers}{/if}.</li>
        <li>Still waits for you: a text with a command for a bot, a link elsewhere, an @mention or a hidden character.</li>
        <li>Other kinds of writes, and other repositories, still wait for you.</li>
        <li>Undo it any time: {d.account ?? 'the account'}’s page under Settings → Sources lists it, where you can remove it.</li>
      </ul>
    {/if}
    <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={() => send(open!)} />
    <div class="actions">
      <button class="btn primary" disabled={busy || stopped} onclick={() => send(open!)}>{open === 'always' ? 'Allow always' : 'Allow once'}</button>
      <button class="btn quiet" onclick={cancel}>Cancel</button>
    </div>
  </div>
{/if}
<ConfirmDialog open={confirming} question="{g ? 'Refuse' : 'Discard'} it anyway?" detail="loam may be {g ? 'posting' : 'sending'} it now, or may have: look first."
               action={g ? 'Refuse' : 'Discard'} onconfirm={discard} oncancel={() => (confirming = false)} />

<style>
  .decision p, .decision pre, .decision ul, .decision ol, .decision details { flex-basis: 100%; margin: 0; }
  .quote { padding: var(--s2) var(--s3); border-left: 3px solid var(--line-strong); border-radius: 0 var(--radius) var(--radius) 0; background: var(--bg);
           white-space: pre-wrap; overflow-wrap: anywhere; font: var(--fs-sm) / 1.5 var(--mono); max-height: 320px; overflow: auto; }
  .subject { font-weight: 600; overflow-wrap: anywhere; }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .raw { white-space: pre-wrap; }
  .labels { list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: var(--s2); }
  .labels code { padding: 0 var(--s2); border: 1px solid var(--line); border-radius: var(--radius); background: var(--bg); }
  .lines { padding: 0 0 0 var(--s4); display: grid; gap: var(--s2); }
  .lines li { display: grid; gap: var(--s1); }
  .means, .why { color: var(--ink-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .means a, .why a { color: var(--accent); }
  .held { color: var(--warn); font-weight: 600; }
  .sent { font-size: var(--fs-sm); color: var(--ink-2); }
  .sent summary { cursor: pointer; color: var(--ink-2); width: fit-content; }
  .sent > :not(summary) { margin: var(--s1) 0 0; }
  /* Allow always's consequence, and the code either Allow takes: under the row's buttons, the full width. */
  .consequence { flex-basis: 100%; display: grid; gap: var(--s2); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: 10px;
                 background: var(--surface); font-size: var(--fs-sm); }
  .head { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); font-weight: 600; }
  .wider { height: 18px; padding: 0 6px; display: inline-flex; align-items: center; border-radius: 9px; background: var(--warn-soft); color: var(--warn);
           font-size: var(--fs-xs); font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; }
  .consequence ul { margin: 0; padding-left: 1.1em; display: grid; gap: 4px; }
  .widens { color: var(--warn); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
</style>
