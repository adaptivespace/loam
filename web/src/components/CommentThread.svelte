<script lang="ts">
  import { api } from '../lib/api';
  import { ago } from '../lib/format';
  import { renderMarkdown } from '../lib/markdown';
  import { store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { ulid } from '../lib/ulid';

  // A goal's comments: Markdown, an author badge per comment (you, or the agent that wrote it), and
  // its level on one a run above standard wrote: a run it's handed to is at that level at least until it ends.
  type Comment = { id: string; goal_id: string; author: string; body_md: string; created_at: string; edited_at: string | null; restricted: boolean; level?: 'standard' | 'restricted' | 'private' };
  let { goalId }: { goalId: string } = $props();
  let comments = $state<Comment[] | null>(null);
  let draft = $state('');
  let editing = $state<string | null>(null);
  let editDraft = $state('');

  const path = (id: string) => `/goals/${encodeURIComponent(id)}/comments`;
  const count = () => { if (store.goals[goalId] && comments) store.goals[goalId].comment_count = comments.length; };

  $effect(() => {
    const id = goalId;
    comments = null;
    api.get<{ comments: Comment[] }>(path(id)).then(
      (r) => id === goalId && (comments = r.comments),
      () => toast('Couldn’t load the comments', { tone: 'error' }),
    );
  });

  async function post() {
    const body = draft.trim();
    if (!body || !comments) return;
    const local: Comment = { id: ulid(), goal_id: goalId, author: 'me', body_md: draft, created_at: new Date().toISOString(), edited_at: null, restricted: false };
    comments = [...comments, local];
    draft = '';
    count();
    try {
      const saved = await api.post<Comment>(path(goalId), { id: local.id, body_md: local.body_md });
      comments = comments.map((c) => (c.id === local.id ? saved : c));
    } catch (err) {
      comments = comments.filter((c) => c.id !== local.id);
      draft = local.body_md;
      count();
      toast(`Couldn’t post the comment: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  async function saveEdit(c: Comment) {
    const body = editDraft;
    editing = null;
    if (!body.trim() || body === c.body_md) return;
    comments = comments!.map((x) => (x.id === c.id ? { ...x, body_md: body, edited_at: new Date().toISOString() } : x));
    try {
      const saved = await api.patch<Comment>(`/comments/${c.id}`, { body_md: body });
      comments = comments!.map((x) => (x.id === c.id ? saved : x));
    } catch (err) {
      comments = comments!.map((x) => (x.id === c.id ? c : x));
      toast(`Couldn’t save the comment: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  async function remove(c: Comment) {
    comments = comments!.filter((x) => x.id !== c.id);
    count();
    try {
      await api.del(`/comments/${c.id}`);
      toast('Comment deleted', { action: { label: 'Undo', run: () => void restore(c) } });
    } catch (err) {
      comments = [...comments!, c].sort((a, b) => (a.created_at < b.created_at ? -1 : 1));
      count();
      toast(`Couldn’t delete the comment: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  async function restore(c: Comment) { // undo a delete: post it again (a new id, same words)
    draft = c.body_md;
    await post();
  }

  function keys(e: KeyboardEvent, submit: () => void) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); editing = null; (e.target as HTMLElement).blur(); }
  }
</script>

<section class="thread" aria-label="Comments">
  <h3 class="label">Comments</h3>
  {#if comments === null}
    <p class="muted">Loading…</p>
  {:else}
    {#each comments as c (c.id)}
      <article class="comment">
        <header>
          <span class="author" class:me={c.author === 'me'}>{c.author}</span>
          {#if c.restricted}<span class="restricted" title="Written by a run at {c.level ?? 'restricted'}: a run it's handed to is at least there until it ends">{c.level === 'private' ? 'Private' : 'Restricted'}</span>{/if}
          <time datetime={c.created_at} title={c.created_at}>{ago(c.created_at)}{#if c.edited_at} · edited{/if}</time>
          {#if editing !== c.id}
            <span class="tools">
              <button onclick={() => { editing = c.id; editDraft = c.body_md; }}>Edit</button>
              <button onclick={() => remove(c)}>Delete</button>
            </span>
          {/if}
        </header>
        {#if editing === c.id}
          <!-- svelte-ignore a11y_autofocus -->
          <textarea bind:value={editDraft} autofocus aria-label="Edit comment" onkeydown={(e) => keys(e, () => saveEdit(c))} onblur={() => saveEdit(c)}></textarea>
        {:else}
          <div class="md">{@html renderMarkdown(c.body_md)}</div>
        {/if}
      </article>
    {/each}
    <div class="new">
      <textarea bind:value={draft} placeholder="Add a comment · Markdown · Ctrl+Enter posts" aria-label="New comment" onkeydown={(e) => keys(e, post)}></textarea>
      {#if draft.trim()}<button class="btn primary" onclick={post}>Comment</button>{/if}
    </div>
  {/if}
</section>

<style>
  .thread { display: flex; flex-direction: column; gap: var(--s3); }
  h3 { margin: 0; }
  .comment { display: flex; flex-direction: column; gap: 4px; }
  header { display: flex; align-items: baseline; gap: var(--s2); font-size: var(--fs-xs); color: var(--ink-3); }
  .author { padding: 0 6px; border-radius: 8px; background: var(--hover); color: var(--ink-2); font-weight: 600; line-height: 17px; }
  .author.me { background: var(--accent-soft); color: var(--accent); }
  .restricted { padding: 0 6px; border: 1px solid var(--warn); border-radius: 8px; color: var(--warn); font-weight: 600; line-height: 15px; }
  .tools { margin-left: auto; display: flex; gap: 2px; opacity: 0; }
  .comment:hover .tools, .tools:focus-within { opacity: 1; }
  .tools button { border: 0; background: none; color: var(--ink-3); font-size: var(--fs-xs); padding: 1px 4px; border-radius: 4px; }
  .tools button:hover { background: var(--hover); color: var(--ink); }
  .md { line-height: 1.55; overflow-wrap: anywhere; }
  .md :global(:first-child) { margin-top: 0; }
  .md :global(:last-child) { margin-bottom: 0; }
  .md :global(a) { color: var(--accent); }
  .md :global(code) { font: 0.92em var(--mono); background: var(--hover); padding: 1px 4px; border-radius: 3px; }
  textarea { width: 100%; min-height: 64px; resize: vertical; padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); outline: none; font: var(--fs-md) / 1.5 var(--font); color: var(--ink); }
  textarea:focus { border-color: var(--accent); }
  .new { display: flex; flex-direction: column; align-items: flex-end; gap: var(--s2); }
  .new textarea { min-height: 44px; }
</style>
