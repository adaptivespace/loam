<script lang="ts">
  // An agent's Versions tab: every saved change, newest first, each with what changed from the version before
  // it (its fields in plain words, its soul as a line diff), and Restore, which saves an older version again as the newest.
  import { access, lineDiff, RUNTIMES, versionChanges, type SkillTarget, type Version } from '../lib/agents';
  import { ago } from '../lib/format';
  import { gateway } from '../lib/gateway.svelte';
  import { github } from '../lib/github.svelte';
  import { vaults } from '../lib/vaults.svelte';

  let { versions, skills = [], busy, onRestore }: { versions: Version[]; skills?: SkillTarget[]; busy: boolean; onRestore: (v: Version) => void } = $props();
  let open = $state<number | null>(null);
  const named = (ids: number[]) => ids.map((id) => skills.find((s) => s.id === id)?.name ?? `skill ${id} (deleted)`).join(', ');
  const summary = (v: Version) => `${v.name} · ${RUNTIMES.find(([r]) => r === v.runtime)?.[1] ?? v.runtime}${v.model ? ` · ${v.model}` : ''} · ${access(v.scopes)}`
    + (v.skills?.length ? ` · skills: ${named(v.skills)}` : '');
  // versions are newest first: the one before v is the next in the list
  const before = (i: number) => versions[i + 1];
</script>

<section aria-labelledby="versions-h">
  <h2 id="versions-h" class="sr-only">Versions</h2>
  <p class="sub">Every saved change. Restore saves an older version again as the newest; it never resumes a paused agent.</p>
  <div class="scroll"><table>
    <thead><tr><th>Version</th><th>Saved</th><th>Runtime and access</th><th><span class="sr-only">Actions</span></th></tr></thead>
    <tbody>
      {#each versions as v, i (v.version)}
        <tr>
          <td class="nowrap">v{v.version}{#if v.current} <span class="tag">Current</span>{/if}</td>
          <td class="nowrap">{ago(v.created_at)}</td>
          <td>{summary(v)}{#if v.restored_from} <span class="muted">· restored from v{v.restored_from}</span>{/if}
            {#if before(i)}<button type="button" class="link" aria-expanded={open === v.version} aria-controls="changes-{v.version}"
              onclick={() => (open = open === v.version ? null : v.version)}>{open === v.version ? 'Hide changes' : 'Changes'}</button>{/if}</td>
          <td class="end">{#if !v.current}<button class="btn quiet" onclick={() => onRestore(v)} disabled={busy}>Restore</button>{/if}</td>
        </tr>
        {#if open === v.version && before(i)}
          {@const changes = versionChanges(before(i), v, gateway.accounts, vaults.list, skills, github)}
          {@const soul = lineDiff(before(i).soul_md, v.soul_md)}
          <tr class="changes-row"><td colspan="4"><div class="changes" id="changes-{v.version}">
            <p class="what">From v{before(i).version} to v{v.version}{!changes.length && !soul.length ? ': nothing changed' : ''}</p>
            {#if changes.length}
              <dl>{#each changes as c (c.label)}<dt>{c.label}</dt><dd><del>{c.before}</del> → <ins>{c.after}</ins></dd>{/each}</dl>
            {/if}
            {#if soul.length}
              <p class="what">Soul</p>
              <pre class="diff">{#each soul as l, k (k)}<span class="l {l.op === '+' ? 'add' : l.op === '-' ? 'del' : ''}">{l.op === ' ' ? ' ' : l.op} {l.text}</span>{/each}</pre>
            {/if}
          </div></td></tr>
        {/if}
      {/each}
    </tbody>
  </table></div>
</section>

<style>
  .sub { margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); height: 44px; font-size: var(--fs-sm); }
  .nowrap { white-space: nowrap; }
  .end { text-align: right; padding-right: 0; }
  .tag { font-size: var(--fs-xs); color: var(--accent); margin-left: var(--s1); font-weight: 600; }
  .link { border: 0; background: none; padding: 0; margin-left: var(--s2); color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: var(--fs-xs); }
  .changes-row td { height: auto; padding: 0 0 var(--s3); }
  .changes { display: grid; gap: var(--s2); padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); }
  .what { margin: 0; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); }
  dl { margin: 0; display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s1) var(--s3); font-size: var(--fs-sm); }
  dt { color: var(--ink-3); }
  dd { margin: 0; overflow-wrap: anywhere; color: var(--ink-2); }
  del { color: var(--danger); }
  ins { text-decoration: none; color: var(--ink); font-weight: 500; }
  .diff { margin: 0; max-height: 360px; overflow: auto; font: var(--fs-xs) / 1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
  .diff .l { display: block; color: var(--ink-3); }
  .diff .add { color: var(--ink); background: var(--accent-soft); }
  .diff .del { color: var(--danger); text-decoration: line-through; }
  @media (max-width: 480px) { dl { grid-template-columns: minmax(0, 1fr); } }
</style>
