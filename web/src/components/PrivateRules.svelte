<script lang="ts">
  // Settings → Safety → Who can see what (on Sources before an earlier change): the rules that mark mail and calendar events #private
  // (loam/private_rules.py). Adding one is free, as it only hides more from agents; removing one takes the 6-digit
  // code (lib/freshcode: the server asks).
  // Meetings have theirs on Granola's page: a tag rule with #private.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { bodyOf, draftProblem, ruleText, type PrivateRule, type RuleChoices, type RuleDraft } from '../lib/privaterules';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';

  let rules = $state<PrivateRule[] | null>(null);
  let choices = $state<RuleChoices>({ mail: [], event: [] });
  let draft = $state<RuleDraft>({ kind: 'event', source_id: null, keyword: '' });
  let busy = $state(false);
  let removing = $state<number | null>(null); // the rule whose removal asked for the code
  const gate = new FreshCode();
  const problem = $derived(draftProblem(draft));
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  async function load() {
    const r = await api.get<{ rules: PrivateRule[]; choices: RuleChoices }>('/private-rules');
    [rules, choices] = [r.rules, r.choices];
  }
  onMount(() => void load().catch(() => toast('Couldn’t load the #private rules', { tone: 'error' })));

  async function add(e: SubmitEvent) {
    e.preventDefault();
    if (problem || busy) return;
    busy = true;
    try {
      await api.post('/private-rules', bodyOf(draft));
      draft = { kind: draft.kind, source_id: null, keyword: '' };
      await load();
      toast('Added');
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
    }
  }

  async function remove(id: number) {
    if (busy) return;
    if (removing !== id) { // another rule's code field was up: this one asks its own
      removing = null;
      gate.done();
    }
    busy = true;
    try {
      await api.del(`/private-rules/${id}`, gate.with({}));
      removing = null;
      gate.done();
      await load();
      toast('Removed');
    } catch (err) {
      if (gate.caught(err)) removing = id;
      else fail(err);
    } finally {
      busy = false;
    }
  }
</script>

<section aria-labelledby="private-h" class="rules">
  <h2 id="private-h">#private rules</h2>
  <p class="muted">Mail and calendar events can’t carry a tag, so you mark them by rule. A #private item is private, whatever its account’s or calendar’s level: no agent with a clearance below private sees it, and a run that reads one is private. Adding a rule is free; removing one takes the 6-digit code. For meetings, give a Granola tag rule #private, on its page.</p>
  {#if rules?.length}
    <ul class="plain" aria-label="#private rules">
      {#each rules as r (r.id)}
        <li>
          <div class="line"><span>{ruleText(r)}</span><button class="btn quiet" onclick={() => remove(r.id)} disabled={busy}>Remove</button></div>
          {#if removing === r.id && gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={() => remove(r.id)} />{/if}
        </li>
      {/each}
    </ul>
  {:else if rules}<p class="muted">None yet.</p>{/if}
  <form onsubmit={add}>
    <label class="field"><span>Mark</span>
      <select class="input" bind:value={draft.kind} onchange={() => (draft.source_id = null)} aria-label="Mark">
        <option value="event">Calendar events</option><option value="mail">Mail</option>
      </select></label>
    {#if draft.kind === 'mail'}
      <label class="field"><span>Folder, label or channel</span>
        <select class="input" bind:value={draft.source_id} aria-label="Folder, label or channel">
          <option value={null}>Pick one</option>
          {#each choices.mail as c (c.source_id)}<option value={c.source_id}>{c.integration} › {c.name}</option>{/each}
        </select>
        <span class="hint muted">Its messages only while they’re in that folder, not the folders under it, and the same message in the account’s other folders: a Gmail label’s copy in the inbox too.</span></label>
    {:else}
      <label class="field"><span>Calendar</span>
        <select class="input" bind:value={draft.source_id} aria-label="Calendar">
          <option value={null}>Any calendar</option>
          {#each choices.event as c (c.source_id)}<option value={c.source_id}>{c.integration} › {c.name}</option>{/each}
        </select></label>
      <label class="field"><span>Keyword in the title</span>
        <input class="input" bind:value={draft.keyword} maxlength="100" placeholder="therapy" aria-label="Keyword in the title" />
        <span class="hint muted">Any case. Leave it empty for every event in the calendar. A time-block it matches says “Busy”.</span></label>
    {/if}
    <div class="actions"><button class="btn primary" type="submit" disabled={!!problem || busy}>Add rule</button></div>
  </form>
</section>

<style>
  .rules { margin-top: var(--s6); display: flex; flex-direction: column; gap: var(--s3); }
  .rules h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .rules p { margin: 0; text-wrap: pretty; }
  .plain { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .plain li { padding: var(--s2) 0; border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: var(--s2); }
  .line { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  form { display: flex; flex-direction: column; gap: var(--s3); max-width: 32em; }
</style>
