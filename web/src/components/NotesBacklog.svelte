<script lang="ts">
  // The notes you had, at your pace (#95, loam/notes_backlog.py): whether the curator works through the notes there
  // before the base was intelligent, and how fast. Read from GET /vaults/{id}/backlog, which counts without an agent, so
  // it shows at once and closing the page changes nothing. Two places, one choice (PUT, `pace`):
  // - `step`: Make it intelligent's last step, after the press: "You have N notes. … How should the curator work through
  //   them?", then `onchosen`.
  // - `line`: on the Notes page, under "Intelligent.": the progress, "Working through your notes: 40 of 131, about 10
  //   evenings left", with Change (the same choice, in a native modal <dialog>, full screen on a phone) and Stop; read
  //   again every few seconds while "All of them now" works, so the count rises as it goes, with no duration (none is
  //   measured yet). A run that failed says so, with Try again, offered too while no run is asked for nor running (a
  //   run that ended reporting none, a curator resumed, the day after its run limit). Never asked: a line that asks.
  //   Only new: a quiet one.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import Icon from './Icon.svelte';

  type Pace = 'new' | 'now' | 5 | 10 | 20;
  type Backlog = { available: boolean; curator?: string; pace: 'now' | number | null; chosen: boolean; notes: number; private: number;
    empty: number; too_large: number; done: number; left: number; now_max: number; suggested: 'now' | number;
    evenings: Record<string, number>; run: 'running' | 'asked' | 'failed' | 'paused' | 'capped' | null };

  let { vault, mode = 'line', onchosen }: { vault: { id: number; name: string }; mode?: 'line' | 'step'; onchosen?: (b: Backlog) => void } = $props();

  const uid = $props.id();
  const PACES = [5, 10, 20] as const;
  const EVERY = 5000; // ms between two reads while "All of them now" works
  let st = $state<Backlog | null>(null);
  let picked = $state<Pace | null>(null);
  let busy = $state(false);
  let said = $state('');
  let open = $state(false);
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let opener: HTMLElement | null = null;

  const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en-GB')} ${n === 1 ? one : many}`;
  const evenings = (n: number) => (n === 1 ? '1 evening' : `about ${n.toLocaleString('en-GB')} evenings`);
  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');
  const working = $derived(!!st && st.pace !== null && st.left > 0);

  onMount(() => void load());
  $effect(() => {
    if (!(working && st?.pace === 'now')) return;
    const timer = setTimeout(() => void load(), EVERY);
    return () => clearTimeout(timer);
  });

  async function load() {
    try {
      st = await api.get<Backlog>(`/vaults/${vault.id}/backlog`);
      if (picked === null || (mode === 'line' && !open)) picked = (st.pace ?? (st.chosen ? 'new' : st.suggested)) as Pace;
    } catch {
      st = null; // said nowhere: the rest of the page works without it
    }
  }

  /** What stays out, in words: "6 are empty and 3 are #private, so they stay out." */
  function out(b: Backlog): string {
    const parts = [[b.empty, 'is empty', 'are empty'], [b.too_large, 'is too large to read', 'are too large to read'], [b.private, 'is #private', 'are #private']]
      .filter(([n]) => n).map(([n, one, many]) => `${(n as number).toLocaleString('en-GB')} ${n === 1 ? one : many}`);
    if (!parts.length) return '';
    const n = b.empty + b.too_large + b.private;
    return `${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]}, so ${n === 1 ? 'it stays' : 'they stay'} out. `;
  }

  async function choose(pace: Pace) {
    [busy, said] = [true, ''];
    try {
      st = await api.put<Backlog>(`/vaults/${vault.id}/backlog`, { pace });
      onchosen?.(st);
      if (open) close();
    } catch (err) {
      said = words(err);
    } finally {
      busy = false;
    }
  }

  async function change(e: MouseEvent) {
    opener = e.currentTarget as HTMLElement;
    [open, said] = [true, ''];
    picked = (st?.pace ?? (st && st.left <= st.now_max ? 'now' : st?.suggested ?? null)) as Pace | null;
    await tick();
    dialog?.showModal();
    heading?.focus();
  }

  function close() {
    dialog?.close();
    open = false;
    opener?.focus();
  }
</script>

{#snippet choice(b: Backlog)}
  <fieldset class="choice" disabled={busy}>
    <legend>{b.done ? `${plural(b.left, 'note')} you had ${b.left === 1 ? 'is' : 'are'} left.` : `You have ${plural(b.notes, 'note')}. ${out(b)}`}How should the curator work through them?</legend>
    <p class="hint">It links each one to related notes, below your text, and makes an idea that deserves a page of its own a concept note that links back. Your words stay as they are. Old notes add no to-dos to your Inbox.</p>
    <label class="opt"><input type="radio" name="{uid}-pace" value="new" checked={picked === 'new'} onchange={() => (picked = 'new')} />
      <span>Only new and changed notes<span class="hint">The notes you have stay as they are, until you change one.</span></span></label>
    {#each PACES as p (p)}
      <label class="opt"><input type="radio" name="{uid}-pace" value={p} checked={picked === p} onchange={() => (picked = p)} />
        <span>{p} each evening<span class="hint">{evenings(b.evenings[String(p)])}</span></span></label>
    {/each}
    {#if b.left <= b.now_max}
      <label class="opt"><input type="radio" name="{uid}-pace" value="now" checked={picked === 'now'} onchange={() => (picked = 'now')} />
        <span>All of them now<span class="hint">The curator starts now and shows the count as it goes. You can keep writing, or leave.</span></span></label>
    {/if}
  </fieldset>
  {#if said}<p class="error" role="alert">{said}</p>{/if}
{/snippet}

{#if mode === 'step'}
  {#if st?.available}
    {@render choice(st)}
    <div class="row end"><button type="button" class="btn primary" disabled={busy || picked === null} onclick={() => picked !== null && choose(picked)}>{busy ? 'Saving…' : 'Choose'}</button></div>
  {:else if st}
    <p class="hint">No curator files these notes yet.</p>
  {:else}
    <p class="hint" role="status">Loading…</p>
  {/if}
{:else if st?.available}
  {#if working}
    <p class="backlog" role="status"><span>Working through your notes: {st.done.toLocaleString('en-GB')} of {(st.done + st.left).toLocaleString('en-GB')}{typeof st.pace === 'number' ? `, ${evenings(Math.ceil(st.left / st.pace))} left` : ''}.
      {#if st.run === 'failed'}{st.curator}’s last run failed{st.pace === 'now' ? '.' : ': it tries again this evening.'}
      {:else if st.run === 'paused'}{st.curator} is paused: resume it in Settings → Agents.
      {:else if st.run === 'capped'}{st.curator} has had its runs for today: it goes on in the evenings.
      {:else if st.pace === 'now' && st.run === 'running'}{st.curator} is on it.{/if}</span>
      {#if st.pace === 'now' && (st.run === 'failed' || st.run === null)}<button type="button" class="link" disabled={busy} onclick={() => choose('now')}>Try again</button>{/if}
      <button type="button" class="link" onclick={change}>Change</button>
      <button type="button" class="link" disabled={busy} onclick={() => choose('new')}>Stop</button></p>
  {:else if st.pace !== null && st.done}
    <p class="backlog"><span>The notes you had are worked through: {plural(st.done, 'note')}.</span></p>
  {:else if st.left && !st.chosen}
    <p class="backlog"><span>How should the curator work through the {plural(st.left, 'note')} you had?</span>
      <button type="button" class="btn" onclick={change}>Choose</button></p>
  {:else if st.left}
    <p class="backlog"><span>The {plural(st.left, 'note')} you had stay as they are.</span>
      <button type="button" class="link" onclick={change}>Work through them…</button></p>
  {/if}
  {#if said && !open}<p class="error" role="alert">{said}</p>{/if}
{/if}

{#if open && st}
  <dialog bind:this={dialog} class="flow" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
    <header>
      <h2 id="{uid}-h" tabindex="-1" bind:this={heading}>The notes you had</h2>
      <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
    </header>
    {@render choice(st)}
    <div class="row">
      <button type="button" class="btn quiet" onclick={close}>Cancel</button>
      <button type="button" class="btn primary" disabled={busy || picked === null} onclick={() => picked !== null && choose(picked)}>{busy ? 'Saving…' : 'Choose'}</button>
    </div>
  </dialog>
{/if}

<style>
  .backlog { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .choice { border: 0; padding: 0; margin: 0; display: grid; gap: var(--s2); min-width: 0; }
  legend { padding: 0; margin-bottom: var(--s2); text-wrap: pretty; overflow-wrap: anywhere; }
  .opt { display: flex; align-items: flex-start; gap: var(--s2); min-height: 44px; padding: var(--s1) 0; cursor: pointer; }
  .opt input { accent-color: var(--accent); margin: 4px 0 0; flex: none; width: 18px; height: 18px; }
  .opt > span { display: grid; min-width: 0; }
  .hint { display: block; font-size: var(--fs-sm); color: var(--ink-3); margin: 0; }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .link { min-height: 44px; border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; cursor: pointer; }
  .row { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; margin-top: var(--s3); }
  .row.end { justify-content: flex-end; }
  dialog.flow { width: min(100% - 2 * var(--s4), 640px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  dialog > * + * { margin-top: var(--s4); }
  header { display: flex; align-items: flex-start; gap: var(--s3); }
  h2 { flex: 1; margin: 6px 0 0; font-size: var(--fs-lg); font-weight: var(--title-weight); outline: none; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
