<script lang="ts">
  // The Desk's settings (Settings → Desk before an earlier change), at #/desk/settings: who builds the Desk's pages, and when.
  // The editor is an agent you pick (your chief of staff, or one of its own), kept on your row as your chief of staff is
  // (ADR 0039); "New pages at" is loam's timezone. loam keeps one recurring task, "Desk", in step with both: picking an editor is the whole setup. Below them, each
  // spark, with Delete spark: asked first, as a source's delete is; the Desk drops it when it next loads its sparks.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import type { Agent } from '../lib/agents';
  import { type DeskSettings, type Spark, missingLine } from '../lib/desk';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let agents = $state<Agent[] | null>(null);
  let settings = $state<DeskSettings | null>(null);
  let saving = $state(false);
  let sparks = $state<Spark[] | null>(null);
  let confirming = $state<number | null>(null); // the spark whose delete is being asked
  let deleting = $state(false);

  const loadSparks = () => void api.get<{ sparks: Spark[] }>('/desk/sparks').then((r) => (sparks = r.sparks), () => toast('Couldn’t load your sparks', { tone: 'error' }));

  onMount(() => {
    void api.get<{ agents: Agent[] }>('/agents').then((r) => (agents = r.agents), () => toast('Couldn’t load agents', { tone: 'error' }));
    void api.get<DeskSettings>('/desk/settings').then((s) => (settings = s), () => toast('Couldn’t load the Desk’s settings', { tone: 'error' }));
    loadSparks();
  });

  async function remove(spark: Spark) {
    deleting = true;
    try {
      await api.del(`/desk/sparks/${spark.id}`);
      sparks = sparks?.filter((s) => s.id !== spark.id) ?? null;
      confirming = null;
      toast(`Deleted ${spark.name}`);
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) { // deleted elsewhere (another tab) since the list loaded: as the Desk's 422
        confirming = null;
        toast(`${spark.name} was already deleted elsewhere; showing the sparks as they are`);
        loadSparks();
      } else toast(err instanceof HttpError ? err.message : 'Couldn’t delete the spark', { tone: 'error' });
    } finally {
      deleting = false;
    }
  }

  async function save(change: Partial<{ editor_id: number | null; at: string }>) {
    if (!settings) return;
    saving = true;
    try {
      settings = await api.put<DeskSettings>('/desk/settings', { editor_id: settings.editor?.id ?? null, at: settings.at, ...change });
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t save the Desk’s settings', { tone: 'error' });
    } finally {
      saving = false;
    }
  }
</script>

<section aria-labelledby="desk-settings-h">
  <SettingsHead id="desk-settings-h" title="Desk settings" lead="Who builds a front page for each of your sparks, and when. Sparks are made by talking to your chief of staff, on the Desk." />
  {#if settings === null || agents === null}
    <p class="muted">Loading…</p>
  {:else}
    <div class="field">
      <label for="desk-editor">Desk editor</label>
      <select id="desk-editor" class="input" disabled={saving} value={settings.editor ? String(settings.editor.id) : ''}
              onchange={(e) => save({ editor_id: e.currentTarget.value === '' ? null : Number(e.currentTarget.value) })}>
        <option value="">None</option>
        {#each agents as a (a.id)}<option value={String(a.id)}>{a.name}</option>{/each}
      </select>
      <span class="hint">Your chief of staff, or an agent of its own. It reads each due spark’s candidates and publishes its page.</span>
    </div>
    <div class="field">
      <label for="desk-at">New pages at</label>
      <input id="desk-at" class="input time" type="time" step="60" required disabled={saving} value={settings.at}
             onchange={(e) => e.currentTarget.value && save({ at: e.currentTarget.value })} />
      <span class="hint">In loam’s timezone. Weekly sparks come on their day; “when it matters” sparks are checked then, and get a page only when something clears the bar.</span>
    </div>
    {#if !settings.editor}
      <p class="notice warn" role="status">No editor picked: no pages are built until you pick one.</p>
    {:else}
      {#each settings.missing as m (m.scope)}
        <p class="notice warn" role="status">{missingLine(settings.editor.name, m)}</p>
      {/each}
      {#if settings.task}
        <p class="notice">The task “Desk” is {settings.task.agent}’s, every day at {settings.task.time}: it’s on the board.</p>
      {/if}
    {/if}
    <section class="sparks" aria-labelledby="desk-sparks-h">
      <h2 id="desk-sparks-h">Sparks</h2>
      {#if sparks === null}
        <p class="muted">Loading…</p>
      {:else if !sparks.length}
        <p class="muted">No sparks yet. Start one on the Desk with New spark.</p>
      {:else}
        <ul class="plain">
          {#each sparks as s (s.id)}
            <li>
              <span class="code">{s.code}</span><span class="name">{s.name}</span>
              {#if confirming === s.id}
                <div class="confirm">
                  <span id="spark-delete-{s.id}">Delete {s.name}? It stops, and no new pages come. Its past pages are kept but no longer shown. Its code, {s.code}, can’t be used again.</span>
                  <!-- svelte-ignore a11y_autofocus -->
                  <button type="button" class="btn quiet" autofocus aria-describedby="spark-delete-{s.id}" onclick={() => (confirming = null)}>Cancel</button>
                  <button type="button" class="btn danger" onclick={() => remove(s)} disabled={deleting}>Delete<span class="sr-only"> {s.name}</span></button>
                </div>
              {:else}
                <button type="button" class="btn quiet danger" onclick={() => (confirming = s.id)}><Icon name="trash" size={15} />Delete spark<span class="sr-only"> {s.name}</span></button>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>
  {/if}
</section>

<style>
  .field { display: grid; gap: 6px; max-width: 420px; margin-bottom: var(--s4); }
  .field > label { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .time { width: 140px; }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); }
  .notice { max-width: 560px; margin-bottom: var(--s2); }
  .sparks { max-width: 640px; margin-top: var(--s6); }
  .sparks h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s2); }
  .plain { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .plain li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); min-height: 40px; padding: var(--s1) 0; border-bottom: 1px solid var(--line); }
  .code { font: 500 var(--fs-xs) / 1 var(--mono); letter-spacing: 0.04em; color: var(--ink-3); }
  .name { flex: 1 1 0; min-width: 0; overflow-wrap: anywhere; color: var(--ink); }
  .confirm { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); flex-basis: 100%; padding-bottom: var(--s2); color: var(--ink-2); }
  .confirm > span { flex-basis: 100%; }
</style>
