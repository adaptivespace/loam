<script lang="ts">
  // Settings → Safety → Who can see what: loam's own sources' levels (ADR 0066: goals, contacts, the reading library and
  // your profile's two), Standard, Restricted or Private, saved together for a fresh code, either way (ADR 0066 §8). On
  // Sources before an earlier change.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { LEVEL_NAMES, SOURCE_LEVELS, type SourceLevel } from '../lib/agents';
  import { FreshCode } from '../lib/freshcode.svelte';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';

  // Loam's own levels (GET and PATCH /levels): as saved, and as picked here.
  type Own = Record<'goals' | 'contacts' | 'reading' | 'profile_read' | 'profile_write', SourceLevel>;
  const OWN: [keyof Own, string, string][] = [
    ['goals', 'Goals', 'Your goals, tasks and their comments.'],
    ['contacts', 'Contacts', 'The people loam knows, and what it knows of them.'],
    ['reading', 'Reading library', 'Your documents and highlights.'],
    ['profile_read', 'Your profile, as read', 'What an agent handed USER.md or memory’s view of you counts as having read.'],
    ['profile_write', 'Your profile, as kept', 'Where a run that read up to this level may keep memory about you.'],
  ];
  let saved = $state<Own | null>(null);
  let own = $state<Own | null>(null);
  let saving = $state(false);
  const gate = new FreshCode(); // every change of a level takes the 6-digit code (ADR 0066)
  const changed = $derived(own && saved ? (Object.keys(own) as (keyof Own)[]).filter((k) => own![k] !== saved![k]) : []);
  onMount(() => void api.get<Own>('/levels').then((l) => ([saved, own] = [l, { ...l }])).catch(() => toast('Couldn’t load loam’s own levels', { tone: 'error' })));

  async function saveOwn(e?: SubmitEvent) {
    e?.preventDefault();
    if (!own || !changed.length || saving) return;
    saving = true;
    try {
      const l = await api.patch<Own>('/levels', gate.with(Object.fromEntries(changed.map((k) => [k, own![k]]))));
      gate.done();
      [saved, own] = [l, { ...l }];
      toast('Saved');
    } catch (err) {
      if (!gate.caught(err)) toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
    } finally {
      saving = false;
    }
  }
</script>

{#if own}<section aria-labelledby="own-h" class="own">
  <h2 id="own-h">loam’s own data</h2>
  <p class="muted">Each kind’s level decides which agents read it, and where what they make from it may go. Your profile has two: what reading it counts as, and where a run may keep memory about you.</p>
  <form onsubmit={saveOwn}>
    <ul class="rows">
      {#each OWN as [key, label, hint] (key)}
        <li>
          <span class="what"><b id="own-{key}">{label}</b><span class="hint muted">{hint}</span></span>
          <span class="seg" role="radiogroup" aria-labelledby="own-{key}">
            {#each SOURCE_LEVELS as l (l)}<label class:on={own[key] === l}><input class="sr-only" type="radio" name="own-{key}" value={l} bind:group={own[key]} />{LEVEL_NAMES[l]}</label>{/each}
          </span>
        </li>
      {/each}
    </ul>
    <p class="hint muted">Changing a level, either way, takes your 6-digit code: raising one lets runs that read more write there, and lowering one lets what’s there go further.</p>
    {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
    <div class="actions"><button class="btn primary" type="submit" disabled={!changed.length || saving}>{saving ? 'Saving…' : 'Save'}</button></div>
  </form>
</section>{/if}

<style>
  .own { display: flex; flex-direction: column; gap: var(--s3); }
  .own h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .own p { margin: 0; text-wrap: pretty; }
  .own form { display: flex; flex-direction: column; gap: var(--s3); max-width: 44em; }
  .rows { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .rows li { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s2) var(--s4); padding: var(--s2) 0; border-bottom: 1px solid var(--line); }
  .what { display: flex; flex-direction: column; gap: 2px; flex: 1 1 16em; min-width: 0; }
  .what b { font-weight: 600; }
  .what .hint { font-size: var(--fs-sm); }
  .seg { display: inline-grid; grid-template-columns: repeat(3, minmax(88px, 1fr)); gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg label { display: flex; align-items: center; justify-content: center; height: 32px; padding: 0 var(--s2); border-radius: 6px; font-size: var(--fs-sm); color: var(--ink-2); cursor: pointer; }
  .seg label.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .seg label:has(:focus-visible) { outline: 2px solid var(--accent); outline-offset: 1px; }
</style>
