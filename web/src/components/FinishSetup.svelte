<script lang="ts">
  // Settings → Setup. "Finish setting up loam": the walkthrough's steps (lib/walkthrough), each
  // done or left; one left opens its screen again, which App shows in place of Settings and leaves for Settings again,
  // so About you still writes only what you change there. One that can't be done from here (agents, with no agent
  // runner on this computer) says why, and links to the install guide's section that sets it up: it isn't left, so it
  // has no button. Once nothing is left, one line says so. Then where loam is
  // reached and how it serves https: set on the computer loam runs on (LOAM_PUBLIC_URL, LOAM_HTTPS), where Caddy and
  // the scripts read them, so this page shows them and where they're changed, and changes neither.
  import { tick } from 'svelte';
  import { api } from '../lib/api';
  import { installGuide as guide } from '../lib/session.svelte';
  import { CHECKLIST, left, type Step, type StepName } from '../lib/walkthrough';
  import SettingsHead from './SettingsHead.svelte';

  /** progress: the steps, as Settings read them as it opened. onOpen: App opens that step's screen. returned: the step
   *  whose screen this page opened, back from it; onReturned once the focus is back here. */
  let { progress, onOpen, returned, onReturned }: {
    progress: Promise<Step[]>; onOpen: (steps: Step[], step: StepName) => void; returned?: StepName; onReturned: () => void;
  } = $props();

  type Address = { public_url: string | null; https: 'off' | 'internal' | 'auto' };
  const reached = api.get<Address>('/address'); // where loam is reached, once per visit
  let root = $state<HTMLElement>();

  // Back from a screen this page opened, the keyboard goes on where it was: that step's button (or, waiting for you
  // elsewhere, its link there) if it's still left, else the next one left, else the line that says nothing is. Once: App
  // then forgets the step.
  $effect(() => {
    const step = returned;
    if (!step) return;
    void progress.then(async (steps) => {
      await tick(); // the list, drawn from the same answer
      const rest = left(steps);
      const to = (rest.find((s) => s.step === step) ?? rest[0])?.step;
      root?.querySelector<HTMLElement>(to ? `[data-step="${to}"]` : '#setup-all-done')?.focus();
    }, () => {}).finally(onReturned);
  });

  const STATE = { done: 'Done', skipped: 'Skipped', waiting: 'Waiting for you', unavailable: 'Not set up on this computer' } as const;

  /** How loam serves https, in words: its own Caddy (LOAM_HTTPS), else whatever is in front of it, by its address. */
  function secure({ https, public_url }: Address): string {
    if (https === 'internal') return 'On. loam serves https itself, with a certificate of its own that each of your devices trusts once.';
    if (https === 'auto') return 'On. loam serves https itself, with a certificate from Let’s Encrypt.';
    if (public_url?.startsWith('https://')) return 'On, through something in front of loam, such as a web server of yours or Tailscale.';
    return 'Off: loam itself serves plain http. Something in front of it can serve https, as the install guide shows.';
  }

</script>

<section aria-labelledby="setup-h" bind:this={root}>
  <SettingsHead id="setup-h" title="Setup" lead="What’s left of setting loam up, and where you reach it." />

  <section class="block" aria-labelledby="finish-h">
    <h2 id="finish-h">Finish setting up loam</h2>
    {#await progress}
      <p class="muted">Loading…</p>
    {:then steps}
      {#if left(steps).length}
        <p class="lead">Each takes a minute, and you can skip it again. What you skip waits here.</p>
        <ul aria-labelledby="finish-h">
          {#each steps as s (s.step)}
            {@const waiting = s.state === 'waiting' ? CHECKLIST[s.step].waiting : undefined}
            {@const elsewhere = s.state === 'unavailable' ? CHECKLIST[s.step].unavailable : undefined}
            <li>
              <div class="what"><strong>{CHECKLIST[s.step].label}</strong><span>{waiting?.said ?? elsewhere?.said ?? CHECKLIST[s.step].what}</span></div>
              {#if s.state === 'done'}
                <span class="state done">{STATE.done}</span>
              {:else if s.state === 'unavailable'}
                <span class="state">{STATE.unavailable}</span>
                {#if elsewhere}<a href={guide(elsewhere.section)} target="_blank" rel="noopener noreferrer">{elsewhere.where}</a>{/if}
              {:else if waiting}
                <span class="state">{STATE.waiting}</span>
                <a class="btn" data-step={s.step} href={waiting.href} aria-label="{waiting.where}: {CHECKLIST[s.step].label}">{waiting.where}</a>
              {:else}
                {#if s.state}<span class="state">{STATE[s.state]}</span>{/if}
                <button class="btn" data-step={s.step} aria-label="Do it now: {CHECKLIST[s.step].label}" onclick={() => onOpen(steps, s.step)}>Do it now</button>
              {/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p id="setup-all-done" tabindex="-1">All done: nothing is left to set up.</p>
      {/if}
    {:catch}
      <p class="error">Couldn’t load what’s left to set up. Reload the page to try again.</p>
    {/await}
  </section>

  <section class="block" aria-labelledby="address-h">
    <h2 id="address-h">Where you reach loam</h2>
    <p class="lead">Its address, and whether the connection to it is private (https). Logging in from another device needs https.</p>
    {#await reached}
      <p class="muted">Loading…</p>
    {:then address}
      <dl>
        <dt>Address</dt>
        <dd>{#if address.public_url}<span class="mono">{address.public_url}</span>{:else}Not set: loam doesn’t know the address you reach it at.{/if}</dd>
        <dt>https</dt>
        <dd>{secure(address)}</dd>
      </dl>
      <p class="hint">
        Both are set on the computer loam runs on, so they can’t be changed here:
        <a href={guide('https')} target="_blank" rel="noopener noreferrer">HTTPS, in the install guide</a>.
      </p>
    {:catch}
      <p class="error">Couldn’t load loam’s address. Reload the page to try again.</p>
    {/await}
  </section>
</section>

<style>
  .block { margin-bottom: var(--s7); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s1); }
  .lead { margin: 0 0 var(--s4); color: var(--ink-2); max-width: 64ch; }
  ul { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); max-width: 640px; }
  li { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2) var(--s3); padding: var(--s3) 0; border-bottom: 1px solid var(--line); }
  .what { flex: 1 1 240px; min-width: 0; display: grid; gap: 2px; }
  .what span { font-size: var(--fs-sm); color: var(--ink-3); }
  .state { font-size: var(--fs-sm); color: var(--ink-3); }
  .state.done { color: var(--ink-2); }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s2) var(--s4); margin: 0 0 var(--s4); max-width: 640px; }
  dt { color: var(--ink-3); }
  dd { margin: 0; overflow-wrap: anywhere; }
  .mono { font: var(--fs-sm) var(--mono); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); max-width: 64ch; text-wrap: pretty; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  @media (max-width: 699px) {
    dl { grid-template-columns: minmax(0, 1fr); gap: 2px; }
    dd + dt { margin-top: var(--s2); }
  }
</style>
