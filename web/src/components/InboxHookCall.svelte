<script lang="ts">
  // A hook's call waiting to be handed to its agent (loam/hook_calls.py): in a sentence what it asks ("Zapier news
  // wants Clipper to act"), then the agent, your instruction and the level the run would be raised to, and the call
  // exactly as the agent would get it, raw and never rendered, every hidden or direction-changing character shown as its
  // code (lib/gateway `reveal`; loam already writes them as escapes), a long one clipped until Show all. "Changed since"
  // when it came while an earlier call with its key and other content waited: that one is still there, as it was.
  // Allow once hands it, with no code. Allow for 30 days… and Allow from now on… open what they change, marked wider,
  // and the 6-digit code they take, in place. Dismiss drops it. The Inbox's keys reach `toPrimary` (a: the focus to Allow
  // once, which Enter or a click does), `days` (d), `always` (n) and `drop` (x): no key alone hands anything on (security
  // the easy path). The server stays the judge: a call it can't hand (`problem`), or one that changed since you
  // saw it, says so in its words.
  import { HttpError } from '../lib/api';
  import { LEVEL_NAMES } from '../lib/agents';
  import { board } from '../lib/board.svelte';
  import { ago } from '../lib/format';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { reveal } from '../lib/gateway.svelte';
  import { asks, hookCalls, long, type Decision, type HookCall } from '../lib/hookcalls.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';

  let { c }: { c: HookCall } = $props();
  const gate = new FreshCode();
  let open = $state<'days' | 'always' | null>(null); // the code's place, for a standing allowance
  let busy = $state(false);
  let full = $state(false);
  const said = $derived(asks(c));
  const who = $derived(c.agent ?? 'its agent');
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const DONE: Record<Decision, string> = {
    once: 'Allowed once', days: 'Allowed for 30 days', always: 'Allowed from now on', dismiss: 'Dismissed: nothing was handed on',
  };

  async function decide(action: Decision) {
    if (busy) return;
    busy = true;
    try {
      await hookCalls.decide(c, action, action === 'days' || action === 'always' ? gate.with({}) : {});
      gate.done();
      open = null;
      toast(action === 'dismiss' ? DONE.dismiss : `${DONE[action]}: handed to ${who}`);
    } catch (err) {
      if (open && gate.caught(err)) return; // a code it wants, or one it refused: its words at the field
      fail(err);
    } finally {
      busy = false;
    }
  }

  /** Allow for 30 days… or Allow from now on…: what it changes, and the code, before anything is handed. */
  function standing(how: 'days' | 'always') {
    if (c.problem || busy) return false;
    open = how;
    [gate.asked, gate.code] = [`This lets ${c.hook} hand its calls to ${who} without asking you${how === 'days' ? ' for 30 days' : ''}, so loam checks it’s really you: it needs the 6-digit code your authenticator app shows now.`, ''];
    gate.tries++;
  }
  export const days = () => standing('days');
  export const always = () => standing('always');

  let primaryButton = $state<HTMLButtonElement>();
  let codeBox = $state<HTMLElement>();

  /** a: the focus to Allow once, or to the code's field while it's open; false when there's none. Never allows. */
  export function toPrimary(): boolean {
    const to = open ? codeBox?.querySelector<HTMLElement>('input') : primaryButton;
    if (!to || (to instanceof HTMLButtonElement && to.disabled)) return false;
    to.focus();
    return true;
  }

  export function drop() {
    void decide('dismiss');
  }

  function cancel() {
    open = null;
    gate.done();
  }
</script>

<!-- The row itself, which the Inbox's keys focus (never Allow once: a stray Enter after j, k or x hands nothing on). -->
<div class="what decision" role="group" aria-label={said} tabindex="-1" data-row-focus>
  <span class="kind approve">Approve</span>
  <span class="title">{said}</span>
  <time class="age" datetime={c.created_at}>{ago(c.created_at, board.now)}</time>
  <dl class="facts">
    <dt>Agent</dt><dd>{#if c.agent}<a href="#/settings/agents/{c.agent_id}/rights">{c.agent}</a>{:else}a deleted agent{/if}</dd>
    <dt>Your instruction</dt><dd class="raw">{reveal(c.instruction)}</dd>
    <dt>Level</dt><dd>{LEVEL_NAMES[c.level]}: the run that reads it is raised to it</dd>
  </dl>
  {#if c.changed}<p class="notice" role="note">Changed since: an earlier call with the same key and other content waits too, or was handed already. This is the new one; that one is as it was.</p>{/if}
  <p class="why">What {who} gets, as data from the hook, unverified:</p>
  <pre class="quote" class:clipped={long(c.content) && !full} aria-label="The call">{reveal(c.content)}</pre>
  {#if long(c.content)}<button class="link" aria-expanded={full} onclick={() => (full = !full)}>{full ? 'Show less' : 'Show all'}</button>{/if}
  <p class="means">Allow once makes a task for {who} from your instruction, with this attached. {who} acts with its own rights and nothing more. <a href="#/settings/sources/{c.integration_id}">{c.hook}’s settings</a></p>
  {#if c.problem}<p class="notice danger" role="status">{c.problem}</p>{/if}
</div>
<div class="choices" role="group" aria-label="Decide: {said}">
  {#if !open}
    <button class="btn primary" bind:this={primaryButton} aria-keyshortcuts="a" title="Allow once (a goes here, Enter allows)"
            disabled={busy || !!c.problem} onclick={() => decide('once')}>Allow once</button>
    <button class="btn" aria-keyshortcuts="d" aria-expanded={false} title="Allow for 30 days (d): shows what it changes first"
            disabled={busy || !!c.problem} onclick={days}>Allow for 30 days…</button>
    <button class="btn" aria-keyshortcuts="n" aria-expanded={false} title="Allow from now on (n): shows what it changes first"
            disabled={busy || !!c.problem} onclick={always}>Allow from now on…</button>
  {/if}
  <button class="btn quiet" aria-keyshortcuts="x" title="Dismiss (x)" disabled={busy} onclick={drop}>Dismiss</button>
</div>
{#if open}
  <div class="consequence" bind:this={codeBox} role="group" aria-label="{open === 'days' ? 'Allow for 30 days' : 'Allow from now on'}: what changes">
    <p class="head">{open === 'days' ? 'Allow for 30 days' : 'Allow from now on'}: what changes <span class="wider">Wider</span></p>
    <ul>
      <li class="widens">This call goes to {who}, and so do {c.hook}’s later calls, without asking you{open === 'days' ? ', for 30 days' : ', until you take it back'}.</li>
      <li>Whoever holds {c.hook}’s token can put any text in front of {who}, within {who}’s rights, the hook’s level and its run caps.</li>
      <li>Past a run cap, calls wait for you here again. Changing the hook’s agent, instruction or level, or Ask me first again on its page, ends it.</li>
    </ul>
    <CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={() => decide(open!)} />
    <div class="actions">
      <button class="btn primary" disabled={busy} onclick={() => decide(open!)}>{open === 'days' ? 'Allow for 30 days' : 'Allow from now on'}</button>
      <button class="btn quiet" onclick={cancel}>Cancel</button>
    </div>
  </div>
{/if}

<style>
  .decision p, .decision pre, .decision dl { flex-basis: 100%; margin: 0; }
  .facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px var(--s3); font-size: var(--fs-sm); }
  .facts dt { color: var(--ink-3); }
  .facts dd { margin: 0; overflow-wrap: anywhere; }
  .facts a, .means a { color: var(--accent); }
  .raw { white-space: pre-wrap; }
  .quote { padding: var(--s2) var(--s3); border-left: 3px solid var(--line-strong); border-radius: 0 var(--radius) var(--radius) 0; background: var(--bg);
           white-space: pre-wrap; overflow-wrap: anywhere; font: var(--fs-sm) / 1.5 var(--mono); }
  .quote.clipped { max-height: 16em; overflow: hidden; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); font-size: var(--fs-sm); }
  .means, .why { color: var(--ink-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .consequence { flex-basis: 100%; display: grid; gap: var(--s2); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: 10px;
                 background: var(--surface); font-size: var(--fs-sm); min-width: 0; }
  .head { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); font-weight: 600; }
  .wider { height: 18px; padding: 0 6px; display: inline-flex; align-items: center; border-radius: 9px; background: var(--warn-soft); color: var(--warn);
           font-size: var(--fs-xs); font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; }
  .consequence ul { margin: 0; padding-left: 1.1em; display: grid; gap: 4px; overflow-wrap: anywhere; }
  .widens { color: var(--warn); }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
  @media (max-width: 560px) { .facts { grid-template-columns: minmax(0, 1fr); } .facts dd { margin-bottom: var(--s1); } }
</style>
