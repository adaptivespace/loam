<script lang="ts" module>
  // Just made: its page opens with how to subscribe. Module state, because creating one moves to its own hash.
  let justMade: number | null = null;
</script>

<script lang="ts">
  // One shared calendar: its link (copy it again any time; rotate is for a link that leaked;
  // download the .ics once), what it shares (tags or all goals, horizons, detail, done and linked goals), and stop
  // sharing. Rotate and delete both say subscribers keep the last copy their app fetched.
  import { onDestroy, onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { blankFeed, DETAILS, draftOf, feedUrl, holds, HORIZONS, loadFeeds, type Feed, type FeedDraft } from '../lib/feeds';
  import { ago } from '../lib/format';
  import { cleanTag, tagKey } from '../lib/tags';
  import { tagStore } from '../lib/tagstore.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';

  let { id }: { id: number | 'new' } = $props();
  let item = $state<Feed | null>(null);
  let draft = $state<FeedDraft>(blankFeed());
  let other = $state('');
  let busy = $state(false);
  let fresh = $state(false); // just made or rotated: show how to subscribe
  let confirming = $state<'rotate' | 'delete' | null>(null);

  const isNew = $derived(id === 'new');
  const valid = $derived(!!draft.name.trim() && (draft.all_goals || draft.tags.length > 0) && draft.horizons.length > 0);
  const dirty = $derived(isNew || (!!item && JSON.stringify(draft) !== JSON.stringify(draftOf(item))));
  const webcal = (f: Feed) => feedUrl(f).replace(/^https?:/, 'webcal:');
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  function adopt(f: Feed) {
    item = f;
    draft = draftOf(f);
  }

  // A load still on its way when you leave is for a page no longer shown. It reads the id once, as `id` follows the
  // route even after the page is gone. Neither its failure nor a delete then takes you to the list of them from where
  // you went.
  let gone = false;
  onDestroy(() => (gone = true));
  onMount(async () => {
    void tagStore.load().catch(() => {});
    if (isNew) return;
    const at = id; // the calendar shown when it began
    try {
      const f = (await loadFeeds()).find((x) => x.id === at);
      if (!f) throw new Error();
      adopt(f);
      fresh = justMade === f.id;
      justMade = null;
    } catch {
      if (gone) return;
      toast('Couldn’t load that shared calendar', { tone: 'error' });
      location.hash = '#/settings/shared';
    }
  });

  function toggle<T>(list: T[], x: T): T[] {
    return list.includes(x) ? list.filter((y) => y !== x) : [...list, x];
  }

  function addOther() {
    const t = cleanTag(other);
    if (!t) return void (other.trim() && toast('A tag starts with a letter, then letters, digits, _ or -', { tone: 'error' }));
    if (!draft.tags.includes(tagKey(t))) draft.tags = [...draft.tags, tagKey(t)];
    other = '';
  }

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!valid || busy) return;
    busy = true;
    try {
      const body = { ...draft, name: draft.name.trim() };
      if (isNew) {
        justMade = (await api.post<Feed>('/feeds', body)).id;
        // Its page opens, even once you've left (`gone`): it shows how to subscribe to it, once.
        location.hash = `#/settings/shared/${justMade}`;
      } else {
        adopt(await api.patch<Feed>(`/feeds/${item!.id}`, body));
        toast('Saved');
      }
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
    }
  }

  async function confirm() {
    const action = confirming;
    confirming = null;
    try {
      if (action === 'rotate') {
        adopt(await api.post<Feed>(`/feeds/${item!.id}/rotate`));
        fresh = true;
        toast('New link made. The old one has stopped working.');
      }
      if (action === 'delete') {
        await api.del(`/feeds/${item!.id}`);
        toast(`Stopped sharing “${item!.name}”`);
        if (!gone) location.hash = '#/settings/shared';
      }
    } catch (err) {
      fail(err);
    }
  }

  async function copy(field: HTMLElement | null) {
    try {
      await navigator.clipboard.writeText(feedUrl(item!));
      toast('Link copied');
    } catch {
      if (field instanceof HTMLInputElement) field.select();
      toast('Couldn’t copy; it’s selected, press Ctrl+C', { tone: 'error' });
    }
  }
</script>

{#snippet subscribe(f: Feed)}
  <p><b>Google Calendar:</b> Other calendars → + → From URL.</p>
  <p><b>Apple Calendar:</b> <a href={webcal(f)}>open it in Calendar</a>, or File → New Calendar Subscription.</p>
  <p><b>Outlook:</b> Add calendar → Subscribe from web.</p>
{/snippet}

<SettingsHead title={item?.name ?? 'New shared calendar'} parent={{ href: '#/settings/shared', label: 'Shared calendars' }}
  lead={item ? `${holds(item)} · ${item.last_fetched_at ? `last fetched ${ago(item.last_fetched_at)}` : 'not fetched yet'}` : 'Pick what it shares; its link is made when you create it.'} />

{#if !isNew && !item}
  <p class="muted">Loading…</p>
{:else}
  {#if item}
    <section class="group" aria-labelledby="link-h">
      <h2 id="link-h">Link</h2>
      {#if item.path}
        <div class="copyrow">
          <input class="input mono" readonly value={feedUrl(item)} aria-label="Link for {item.name}" onfocus={(e) => e.currentTarget.select()} />
          <button class="btn" onclick={(e) => copy(e.currentTarget.previousElementSibling as HTMLElement)}>Copy link</button>
        </div>
      {:else}
        <p class="notice">The link can’t be shown since the server’s key changed. It still works; Rotate to get one you can copy.</p>
      {/if}
      {#if fresh}
        <div class="fresh" role="status">
          <strong>Send this link to whoever should see the calendar.</strong>
          {@render subscribe(item)}
          <button class="btn quiet" onclick={() => (fresh = false)}>Got it</button>
        </div>
      {/if}
      <div class="actions">
        {#if confirming === 'rotate'}
          <span class="ask" role="alert">New link? The old one stops updating for everyone; subscribers keep the last copy their app fetched.</span>
          <!-- svelte-ignore a11y_autofocus -->
          <button class="btn quiet" autofocus onclick={() => (confirming = null)}>Cancel</button>
          <button class="btn danger" onclick={confirm}>Rotate</button>
        {:else}
          <a class="btn" href="/ui/api/feeds/{item.id}/download" download>Download .ics</a>
          <button class="btn quiet" onclick={() => (confirming = 'rotate')}>Rotate</button>
        {/if}
      </div>
      {#if !fresh}
        <details class="how"><summary>How to subscribe</summary>{@render subscribe(item)}</details>
      {/if}
    </section>
  {/if}

  <form class="group form" onsubmit={save} aria-label={isNew ? 'New shared calendar' : 'What it shares'}>
    <h2>What it shares</h2>
    <label class="field"><span>Name <em>· subscribers see it</em></span>
      <input class="input" bind:value={draft.name} placeholder="e.g. Work week" maxlength="60" autocomplete="off" />
    </label>

    <fieldset>
      <legend>Goals with any of these tags</legend>
      <div class="chips">
        {#each tagStore.pinned as t (t.id)}
          <button type="button" class="chip" data-badge={t.badge} aria-pressed={draft.tags.includes(t.key)} disabled={draft.all_goals} onclick={() => (draft.tags = toggle(draft.tags, t.key))}>#{t.display}</button>
        {/each}
        {#each draft.tags.filter((k) => !tagStore.pinnedKeys.has(k)) as k (k)}
          <button type="button" class="chip" aria-pressed="true" disabled={draft.all_goals} onclick={() => (draft.tags = toggle(draft.tags, k))}>#{tagStore.display(k)} ×</button>
        {/each}
        <input class="input other" bind:value={other} placeholder="Another tag" aria-label="Another tag" disabled={draft.all_goals}
          onkeydown={(e) => e.key === 'Enter' && (e.preventDefault(), addOther())} onblur={addOther} />
      </div>
      <label class="check"><input type="checkbox" bind:checked={draft.all_goals} /> All goals, whatever their tags</label>
    </fieldset>

    <fieldset>
      <legend>Horizons</legend>
      <div class="row">
        {#each HORIZONS as [h, label] (h)}
          <label class="check"><input type="checkbox" checked={draft.horizons.includes(h)} onchange={() => (draft.horizons = toggle(draft.horizons, h))} /> {label}</label>
        {/each}
      </div>
      <p class="hint">Day goals land on their day, at their time if they have one; a Week or Month goal spans its period as an all-day event.</p>
    </fieldset>

    <fieldset>
      <legend>Detail</legend>
      <div class="seg">
        {#each DETAILS as [d, label] (d)}
          <label class:on={draft.detail === d}><input type="radio" name="detail" value={d} bind:group={draft.detail} />{label}</label>
        {/each}
      </div>
      <p class="hint">{DETAILS.find(([d]) => d === draft.detail)![2]}</p>
    </fieldset>

    <fieldset>
      <legend>Also</legend>
      <div class="row">
        <label class="check"><input type="checkbox" bind:checked={draft.include_done} /> Done goals, ticked ✓</label>
        <label class="check"><input type="checkbox" bind:checked={draft.include_linked} /> Goals linked to an event in your calendar</label>
      </div>
    </fieldset>

    <div class="actions">
      <button class="btn primary" disabled={!valid || !dirty || busy}>{isNew ? 'Create link' : 'Save'}</button>
      {#if isNew}<a class="btn quiet" href="#/settings/shared">Cancel</a>{:else if dirty}<button type="button" class="btn quiet" onclick={() => adopt(item!)}>Discard</button>{/if}
      {#if !draft.all_goals && !draft.tags.length}<span class="hint">Pick a tag, or All goals.</span>{/if}
    </div>
  </form>

  {#if item}
    <section class="danger-zone">
      {#if confirming === 'delete'}
        <span role="alert">Stop sharing? Subscribers keep the last copy their app fetched.</span>
        <!-- svelte-ignore a11y_autofocus -->
        <button class="btn quiet" autofocus onclick={() => (confirming = null)}>Cancel</button>
        <button class="btn danger" onclick={confirm}>Delete</button>
      {:else}
        <button class="btn quiet danger" onclick={() => (confirming = 'delete')}><Icon name="trash" size={15} />Delete</button>
      {/if}
    </section>
  {/if}
{/if}

<style>
  .group { display: grid; gap: var(--s3); margin: 0 0 var(--s7); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .form { gap: var(--s5); }
  .field { display: grid; gap: 6px; max-width: 360px; }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .field em { font-style: normal; font-weight: 400; color: var(--ink-3); }
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: var(--s2); min-width: 0; }
  legend { padding: 0; margin-bottom: var(--s2); font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .chips, .row { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); align-items: center; }
  .chips { gap: var(--s2); }
  .chip { height: 28px; padding: 0 var(--s3); border: 1px solid var(--line-strong); border-radius: 14px; background: none; color: var(--ink-2); font-size: var(--fs-sm); }
  .chip[data-badge] { color: color-mix(in srgb, var(--b) 70%, var(--ink)); }
  .chip[aria-pressed='true'] { border-color: var(--accent); background: var(--accent-soft); color: var(--ink); font-weight: 600; }
  .chip:disabled { opacity: 0.4; }
  .other { height: 28px; width: 140px; font-size: var(--fs-sm); }
  .check { display: inline-flex; align-items: center; gap: 6px; min-height: 28px; color: var(--ink-2); cursor: pointer; }
  .check input { accent-color: var(--accent); margin: 0; }
  .hint { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); }
  .seg { display: inline-flex; padding: 2px; gap: 2px; border-radius: var(--radius); background: var(--hover); justify-self: start; }
  .seg label { position: relative; display: inline-flex; align-items: center; height: 28px; padding: 0 var(--s3); border-radius: 4px; color: var(--ink-2); font-weight: 500; cursor: pointer; }
  .seg label.on { background: var(--surface); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.08); }
  .seg label:has(:focus-visible) { outline: 2px solid var(--accent); outline-offset: 1px; }
  .seg input { position: absolute; opacity: 0; width: 1px; height: 1px; margin: 0; }
  .actions { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; }
  .actions a.btn { text-decoration: none; color: var(--ink); }
  .ask { font-size: var(--fs-sm); color: var(--ink-2); flex-basis: 100%; }
  .copyrow { display: flex; gap: var(--s2); }
  .copyrow .input { flex: 1; min-width: 0; font-size: var(--fs-sm); text-overflow: ellipsis; color: var(--ink-2); }
  .mono { font-family: var(--mono); }
  .how > p, .fresh > p { margin: var(--s1) 0 0; }
  .fresh { display: grid; gap: var(--s1); padding: var(--s3) var(--s4); border: 1px solid var(--accent); border-radius: var(--radius); background: var(--accent-soft); font-size: var(--fs-sm); }
  .fresh .btn { justify-self: start; margin-left: calc(-1 * var(--s3)); }
  .fresh a, .how a { color: var(--accent); }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  .danger-zone > span { flex-basis: 100%; }
</style>
