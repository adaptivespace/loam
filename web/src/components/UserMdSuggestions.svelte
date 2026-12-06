<script lang="ts">
  // USER.md's Suggestions, on User & Memory above its history: what an agent's nightly review of memory's card
  // suggests changing, each with its reason, the card's facts it rests on and its run, and the change in NoteConflict's
  // side-by-side view, as the history's. Approve applies it to USER.md as it is now, as the agent's change (`replaced`
  // hands the editor the new file); one that no longer applies turns stale and says why, and nothing is written. Dismiss
  // keeps it from being suggested again. Shown only while there are any.
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { suggestions, type Suggestion } from '../lib/suggestions.svelte';
  import { toast } from '../lib/toasts.svelte';
  import NoteConflict from './NoteConflict.svelte';

  type UserMd = { body: string; etag: string; size: number; limit: number; version: number | null };
  let { busy = false, replaced }: { busy?: boolean; replaced: (file: UserMd) => void } = $props();
  let deciding = $state(false);

  /** Approve (the change as its diff showed it: `etag` is its `before`'s, so a USER.md changed since is a 412) or dismiss,
   *  then the list again: a stale one stays, saying why, and after a 412 the diff is the one Approve would write now. */
  async function decide(s: Suggestion, how: 'approve' | 'dismiss') {
    deciding = true;
    try {
      const r = await api.post<{ user_md?: UserMd }>(`/user-md/suggestions/${s.id}/${how}`, how === 'approve' ? { etag: s.etag } : undefined);
      if (r.user_md) replaced(r.user_md);
      toast(how === 'approve' ? `Approved: USER.md has ${s.agent}’s change` : 'Dismissed: it won’t be suggested again');
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t do that', { tone: 'error' });
      // USER.md changed elsewhere: the editor shows it as it is now too, unless you have something unsaved there
      if (err instanceof HttpError && err.code === 'changed') {
        const now = await api.get<UserMd>('/user-md').catch(() => null);
        if (now && !busy) replaced(now);
      }
    } finally {
      await suggestions.load().catch(() => {});
      deciding = false;
    }
  }

  const actions = (s: Suggestion) => [
    ...(s.state === 'waiting' && !s.why ? [{ label: 'Approve', primary: true, run: () => void decide(s, 'approve') }] : []), // known not to apply: Dismiss only
    { label: 'Dismiss', run: () => void decide(s, 'dismiss') },
  ];
</script>

{#if suggestions.list.length}
  <h3 id="suggestions-h">Suggestions</h3>
  <p class="lead">What an agent’s nightly review of memory suggests changing. Approve applies it to USER.md as it is now, as that agent’s change; Dismiss keeps it from being suggested again.</p>
  <ol class="suggestions" aria-labelledby="suggestions-h">
    {#each suggestions.list as s (s.id)}
      <li>
        <div class="row">
          <span class="author">{s.agent}</span>
          {#if s.run_id && s.agent.endsWith(' (deleted)')}<span>run {s.run_id}</span>
          {:else if s.run_id}<a href="#/settings/agents/{s.agent_id}/runs">run {s.run_id}</a>{/if}
          <span class="when" title={s.created_at}>{ago(s.created_at)}</span>
          {#if s.state === 'stale'}<span class="state">Stale</span>{/if}
        </div>
        <p class="reason">{s.reason}</p>
        {#if s.facts.length}
          <p class="label" id="facts-{s.id}">From memory</p>
          <ul class="facts" aria-labelledby="facts-{s.id}">{#each s.facts as f, i (i)}<li>{f}</li>{/each}</ul>
        {/if}
        {#if s.why}
          <p class="notice warn">{s.state === 'stale' ? 'Stale, nothing was written' : 'No longer applies to USER.md as it is now'}: {s.why}.</p>
        {/if}
        {#if s.after !== null}
          <NoteConflict title="{s.agent}’s suggestion, {ago(s.created_at)}" left={{ label: 'Before', text: s.before }} right={{ label: 'After', text: s.after }}
            explain={s.why ? 'The change as it was suggested, against USER.md as it was then.' : 'What Approve writes, against USER.md as it is now.'}
            busy={busy || deciding} actions={actions(s)} />
        {:else}
          <div class="actions">{#each actions(s) as a (a.label)}<button class="btn" class:primary={a.primary} disabled={busy || deciding} onclick={a.run}>{a.label}</button>{/each}</div>
        {/if}
      </li>
    {/each}
  </ol>
{/if}

<style>
  h3 { font-size: var(--fs-md); font-weight: 600; margin: var(--s5) 0 var(--s1); }
  .lead { margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .suggestions { list-style: none; margin: 0 0 var(--s3); padding: 0; border-top: 1px solid var(--line); }
  .suggestions > li { display: grid; gap: var(--s2); padding: var(--s3) 0; border-bottom: 1px solid var(--line); min-width: 0; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .row a { color: inherit; text-underline-offset: 2px; }
  .author { font-weight: 600; color: var(--ink); }
  .state { color: var(--warn); font-weight: 600; }
  .reason { margin: 0; overflow-wrap: anywhere; }
  .label { margin: 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink-2); }
  .facts { margin: 0; padding-left: var(--s4); font-size: var(--fs-sm); color: var(--ink-2); overflow-wrap: anywhere; }
  .notice { margin: 0; }
  .actions { display: flex; flex-wrap: wrap; gap: var(--s2); }
</style>
