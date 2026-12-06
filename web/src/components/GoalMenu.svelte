<script lang="ts">
  import { onMount } from 'svelte';
  import { board } from '../lib/board.svelte';
  import { connection } from '../lib/connection.svelte';
  import { events } from '../lib/events.svelte';
  import { bind } from '../lib/keys';
  import { remove as removeGoals } from '../lib/actions';
  import { MAX_DEPTH, PALETTE, store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  const NAMES = ['Yellow', 'Pink', 'Green', 'Blue', 'Purple', 'Orange'];
  let { id, x, y, align }: { id: string; x: number; y: number; align: 'start' | 'end' } = $props();
  const goal = $derived(store.goals[id]);
  let el: HTMLElement | undefined = $state();
  // Offline: a goal the server has takes a tick and new subgoals only; one captured offline changes too, but
  // repeating, planning again and blocking need the server.
  const frozen = $derived(!store.editable(id));
  const why = (off: boolean) => (off ? 'Needs a connection' : undefined);
  let pos = $state({ left: -9999, top: -9999 }); // measured before it becomes visible

  /** Close first, then act on the captured id: props are live, so `id` is null once the menu closes. */
  function act(fn: (goalId: string) => void) {
    const goalId = id;
    board.menu = null;
    fn(goalId);
  }

  const setColor = (c: string | null) => act((g) => store.update(g, { color: c }));
  const reschedule = () => act((g) => (board.moving = g));
  const planAgain = () => act((g) => (board.planning = g));
  const tags = () => act((g) => (board.tagging = [g]));
  const repeat = () => act((g) => { board.details = g; board.detailsFocus = 'repeat'; });
  const subgoal = () =>
    act((g) => {
      const goal = store.goals[g];
      if (!goal) return;
      if (store.ancestors(goal).length + 1 > MAX_DEPTH) return void toast(`Subgoals go at most ${MAX_DEPTH} levels deep`);
      board.details = null;
      board.selected = g;
      board.setOpen(g, true);
      board.subCapture = g;
    });
  const remove = () => act((g) => void removeGoals([g]));
  // Time-blocking (P6): a timed day goal, not linked yet, and a calendar to put it in.
  const blockable = $derived(!!goal && goal.horizon === 'day' && !!goal.start_time && !goal.recurring && !!events.timeBlock && !events.linkedTo(goal.id).length);
  const block = () => act((g) => store.goals[g] && void events.block(store.goals[g]));

  function step(delta: number) {
    const items = [...el!.querySelectorAll<HTMLElement>('[role^=menuitem]:not(:disabled)')];
    const i = items.indexOf(document.activeElement as HTMLElement);
    items[(i + delta + items.length) % items.length]?.focus();
  }

  onMount(() => {
    const w = el!.offsetWidth, h = el!.offsetHeight;
    const left = align === 'end' ? x - w : x;
    const top = y + h > innerHeight - 8 ? Math.max(8, y - h - 36) : y; // flip above when it would overflow
    pos = { left: Math.min(Math.max(8, left), innerWidth - w - 8), top };
    el!.querySelector<HTMLElement>('[role=menuitem]:not(:disabled)')?.focus();
    return bind(
      { selPrev: () => step(-1), selNext: () => step(1), colPrev: () => step(-1), colNext: () => step(1), escape: () => (board.menu = null) },
      { exclusive: true, priority: 3 },
    );
  });
</script>

<svelte:window onpointerdown={(e) => !el?.contains(e.target as Node) && (board.menu = null)} onresize={() => (board.menu = null)} />

{#if goal}
  <div class="menu" role="menu" aria-label="Actions for {goal.title}" bind:this={el} style:left="{pos.left}px" style:top="{pos.top}px">
    <div class="swatches" role="group" aria-label="Color">
      {#each PALETTE as c, i}
        <button role="menuitemradio" aria-checked={goal.color === c} class="swatch" class:on={goal.color === c} style:--c={c} disabled={frozen}
          aria-label={NAMES[i]} title={why(frozen) ?? `${NAMES[i]} (c then ${i + 1})`} onclick={() => setColor(goal.color === c ? null : c)}></button>
      {/each}
      {#if goal.color}
        <button role="menuitem" class="none" disabled={frozen} title={why(frozen) ?? 'No color (c then 0)'} onclick={() => setColor(null)}>None</button>
      {/if}
    </div>
    <div class="sep"></div>
    <button role="menuitem" class="item" disabled={frozen} title={why(frozen)} onclick={reschedule}><Icon name="reschedule" size={16} /><span>Reschedule…</span><kbd>m</kbd></button>
    <button role="menuitem" class="item" disabled={!connection.online} title={why(!connection.online)} onclick={planAgain}><Icon name="repeat" size={16} /><span>Plan again…</span></button>
    <button role="menuitem" class="item" disabled={frozen} title={why(frozen)} onclick={tags}><Icon name="tag" size={16} /><span>Tags…</span><kbd>#</kbd></button>
    {#if goal.horizon && goal.horizon !== 'life'}
      <button role="menuitem" class="item" disabled={!connection.online} title={why(!connection.online)} onclick={repeat}><Icon name="repeat" size={16} /><span>{goal.recurring ? 'Repeats…' : 'Repeat…'}</span><kbd>r</kbd></button>
    {/if}
    {#if blockable}
      <button role="menuitem" class="item" disabled={!connection.online} title={why(!connection.online)} onclick={block}><Icon name="calendar" size={16} /><span>Block in {events.timeBlock?.name}</span><kbd>b</kbd></button>
    {/if}
    {#if !goal.recurring}
      <button role="menuitem" class="item" onclick={subgoal}><Icon name="subgoal" size={16} /><span>Add subgoal</span><kbd>⇧N</kbd></button>
    {/if}
    <div class="sep"></div>
    <button role="menuitem" class="item danger" disabled={frozen} title={why(frozen)} onclick={remove}><Icon name="trash" size={16} /><span>{goal.recurring ? 'Skip or end…' : 'Delete'}</span><kbd>Del</kbd></button>
  </div>
{/if}

<style>
  .menu {
    position: fixed; z-index: 55; width: 232px; padding: var(--s2) var(--s1);
    background: var(--raised); border: 1px solid var(--line); border-radius: 10px; box-shadow: var(--shadow);
    animation: appear 120ms var(--ease);
  }
  @keyframes appear { from { opacity: 0; translate: 0 -4px; } }
  .swatches { display: flex; align-items: center; gap: 6px; padding: var(--s1) var(--s2) var(--s2); }
  .swatch { width: 20px; height: 20px; padding: 0; border: 0; border-radius: 50%; background: var(--c); box-shadow: inset 0 0 0 1px rgb(0 0 0 / 0.08); }
  .swatch.on { box-shadow: 0 0 0 2px var(--raised), 0 0 0 3.5px var(--c); }
  .none { margin-left: auto; border: 0; background: none; color: var(--ink-3); font-size: var(--fs-sm); padding: 2px 4px; border-radius: 4px; }
  .none:hover { color: var(--ink); background: var(--hover); }
  .sep { height: 1px; margin: var(--s1) var(--s2); background: var(--line); }
  .item { width: 100%; height: 32px; display: flex; align-items: center; gap: var(--s3); padding: 0 var(--s2); border: 0; border-radius: 6px; background: none; color: var(--ink); text-align: left; }
  .item span { flex: 1; }
  .item kbd { padding: 1px 5px; border-bottom-width: 1px; }
  .item:hover, .item:focus-visible { background: var(--hover); outline: none; }
  .item.danger { color: var(--danger); }
  .menu :disabled { opacity: 0.45; cursor: not-allowed; }
  .item:disabled:hover { background: none; }
</style>
