<script lang="ts">
  import { pullAssignee } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { board } from '../lib/board.svelte';
  import { splitTime } from '../lib/format';
  import { pullTags } from '../lib/tags';
  import type { Horizon } from '../lib/periods';
  import { MAX_DEPTH, store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';

  /** parentId: start as a subgoal (Shift+N). above: the goal Tab nests under. */
  let { horizon, periodStart, parentId = null, above = null, onClose }: {
    horizon: Horizon; periodStart: string | null; parentId?: string | null; above?: string | null; onClose: () => void;
  } = $props();
  let value = $state('');
  // svelte-ignore state_referenced_locally
  let parent = $state<string | null>(parentId);
  let input: HTMLInputElement | undefined = $state();
  const level = $derived(parent && store.goals[parent] ? store.ancestors(store.goals[parent]).length + 1 : 0);

  $effect(() => input?.focus());

  function save(): string | null {
    if (!value.trim()) return null;
    // #tags typed here become the goal's tags and leave the title, and so does an agent's @name, which
    // assigns it to that agent's id; a time is read from what's left.
    const pulled = pullTags(value);
    const { title, assignee } = pullAssignee(pulled.title, agentStore.list);
    const fields = { tags: pulled.tags, ...(assignee ? { assignee_id: assignee.id, assignee: assignee.name } : {}) };
    const goal = parent
      ? store.create({ horizon: null, period_start: null, title, ...fields, parent_id: parent })
      : store.create({ horizon, period_start: periodStart, ...fields, ...(horizon === 'day' ? splitTime(title) : { title }) });
    if (parent) board.setOpen(parent, true);
    value = '';
    board.selected = goal.id;
    return goal.id;
  }

  /** Tab: become a subgoal of the goal above (or one level deeper under the last sibling); Shift+Tab: back out. */
  function nest(out: boolean) {
    if (out) return void (parent = parent ? (store.goals[parent]?.parent_id ?? null) : null);
    const target = parent ? store.childrenOf(parent, board.today()).at(-1)?.id : above;
    const goal = target && store.goals[target];
    if (!goal) return;
    if (goal.recurring) return void toast('A repeating goal can’t have subgoals');
    if (store.ancestors(goal).length + 1 > MAX_DEPTH) return void toast(`Subgoals go at most ${MAX_DEPTH} levels deep`);
    parent = goal.id;
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      const id = save();
      if (e.shiftKey && id) {
        onClose();
        board.details = id;
      }
    } else if (e.key === 'Tab') {
      e.preventDefault();
      nest(e.shiftKey);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      value = '';
      onClose();
    }
  }
</script>

<div class="capture" style:--depth={level}>
  <span class="ring" aria-hidden="true"></span>
  <input
    bind:this={input}
    bind:value
    onkeydown={onKey}
    onblur={() => { save(); onClose(); }}
    placeholder={parent ? `Subgoal of “${store.goals[parent]?.title ?? ''}” · Shift+Tab to un-nest` : horizon === 'day' ? 'New goal · add 9:30 for a time · Tab nests' : 'New goal · Tab nests it under the one above'}
    aria-label={parent ? 'New subgoal' : 'New goal'}
  />
</div>

<style>
  /* The ring sits where a row's circle does: after the caret gap (8px) and the row's own gap. */
  .capture { flex: none; display: flex; align-items: center; gap: var(--s2); height: var(--row-h); padding: 0 var(--s2) 0 calc(var(--s2) + 16px + var(--depth) * 16px); border-radius: var(--radius); box-shadow: inset 0 0 0 1.5px var(--accent); background: var(--surface); }
  .ring { width: 16px; height: 16px; border-radius: 50%; border: 1.5px dashed var(--ink-3); flex: none; }
  input { flex: 1; min-width: 0; border: 0; outline: none; background: transparent; padding: 0; }
  input::placeholder { color: var(--ink-3); }
</style>
