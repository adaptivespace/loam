<script lang="ts">
  // "On your Mac", at the foot of an agent's Profile tab: the saved agent as files for an interactive Claude Code
  // or OpenCode session, from GET /agents/<id>/export. Labelled not enforced: on your Mac there's no runner, so no network
  // limit and nothing that keeps the files as loam made them; loam's API and gateway still hold. loam refuses it for an
  // agent cleared above standard, or that reads restricted or private data; `blocked` says so before you ask.
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';

  type Exported = { agent: string; runtime: string; enforced: false; files: { path: string; action: 'save' | 'merge'; content: string }[]; command: string };
  let { agentId, blocked, dirty }: { agentId: number; blocked: string; dirty: boolean } = $props();
  let exported = $state<Exported | null>(null);
  let busy = $state(false);

  async function load() {
    busy = true;
    try {
      exported = await api.get<Exported>(`/agents/${agentId}/export`);
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t export it', { tone: 'error' });
    } finally {
      busy = false;
    }
  }
  async function copy(text: string, what: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`Copied ${what}`);
    } catch {
      toast('Couldn’t copy; select the text instead', { tone: 'error' });
    }
  }
  function download(f: Exported['files'][number]) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([f.content], { type: 'text/plain' }));
    a.download = f.path.split('/').at(-1)!;
    a.click();
    URL.revokeObjectURL(a.href);
  }
</script>

<section class="mac" aria-labelledby="mac-h">
  <h2 id="mac-h">On your Mac <span class="badge">Not enforced</span></h2>
  {#if blocked}
    <p class="notice warn" role="status">{blocked}</p>
  {:else if !exported}
    <p class="hint">The saved agent as files for an interactive session in its runtime, with its soul, model, tools and loam’s tools.{dirty ? ' Save first to export your changes.' : ''}</p>
    <button type="button" class="btn" onclick={load} disabled={busy}>Export</button>
  {:else}
    <p class="notice warn" role="status">Not enforced: on your Mac it can reach anything your Mac can, and the files are yours to change. Only loam’s own rules hold, as for any of its tokens.</p>
    <ol class="steps">
      {#each exported.files as f (f.path)}
        <li>
          <div class="file"><span>{f.action === 'merge' ? 'Add to' : 'Save as'} <code>{f.path}</code></span>
            <span class="acts"><button type="button" class="btn quiet small" onclick={() => copy(f.content, f.path)}>Copy</button>
              {#if f.action === 'save'}<button type="button" class="btn quiet small" onclick={() => download(f)}>Download</button>{/if}</span></div>
          <details><summary>Show it</summary><pre>{f.content}</pre></details>
        </li>
      {/each}
      <li>
        <div class="file"><span>Issue it a token (Tokens), then start it: <code>{exported.command}</code></span>
          <span class="acts"><button type="button" class="btn quiet small" onclick={() => copy(exported!.command, 'the command')}>Copy</button></span></div>
      </li>
    </ol>
  {/if}
  <details class="how">
    <summary>How this works</summary>
    <p>In the runner, a run can reach only loam and its model provider and holds no credential but its run token. On your Mac none of that holds: an agent with Shell can do whatever you can. loam still checks every request its token makes, so its loam access, grants and the gateway’s rules hold wherever it runs.</p>
    <p>An agent cleared above standard, or that reads restricted or private data (all goals, contacts, or a restricted or private account through a grant, as Access warns), can’t be exported: it only ever runs in the runner.</p>
  </details>
</section>

<style>
  .mac { display: grid; gap: var(--s3); margin-bottom: var(--s6); }
  h2 { margin: 0; display: flex; align-items: center; gap: var(--s2); font-size: var(--fs-lg); font-weight: 600; }
  .badge { font-size: var(--fs-xs); font-weight: 600; color: var(--warn); padding: 0 6px; border: 1px solid currentColor; border-radius: 9px; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .btn { width: fit-content; }
  .steps { margin: 0; padding-left: 1.3em; display: grid; gap: var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .file { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); flex-wrap: wrap; }
  .acts { display: flex; gap: var(--s1); }
  .small { height: 28px; font-size: var(--fs-xs); }
  code { font: 0.92em var(--mono); background: var(--hover); padding: 1px 4px; border-radius: 3px; overflow-wrap: anywhere; }
  pre { margin: var(--s2) 0 0; max-height: 280px; overflow: auto; padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius);
    background: var(--surface); font: var(--fs-xs) / 1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
  summary { cursor: pointer; font-size: var(--fs-xs); color: var(--ink-3); }
  .how > p + p { margin-top: var(--s2); }
</style>
