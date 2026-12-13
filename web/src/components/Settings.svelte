<script lang="ts">
  // Settings: its grouped nav and the page the hash points at (lib/settings has the map). From 700px the nav sits on
  // the left and #/settings opens its first section, About; on a phone #/settings is the nav itself, a list, and each
  // page has a way back to it. A detail page stays mounted while only its tab changes, so an agent's unsaved draft
  // survives a tab switch. A section carries a count only for what isn't the Inbox's: Setup's steps left, the
  // sources that need a look, the suggestions for USER.md; Approval rules says only that the stop is on.
  import { untrack } from 'svelte';
  import { MediaQuery } from 'svelte/reactivity';
  import { api } from '../lib/api';
  import { gateway } from '../lib/gateway.svelte';
  import { integrations } from '../lib/integrations.svelte';
  import { session } from '../lib/session.svelte';
  import { suggestions } from '../lib/suggestions.svelte';
  import { FIRST, GROUPS, settingsRedirect, settingsRoute } from '../lib/settings';
  import { known, left, type Step, type StepName } from '../lib/walkthrough';
  import AboutApp from './AboutApp.svelte';
  import AboutYou from './AboutYou.svelte';
  import AccountPage from './AccountPage.svelte';
  import Accounts from './Accounts.svelte';
  import Addresses from './Addresses.svelte';
  import AgentPage from './AgentPage.svelte';
  import Agents from './Agents.svelte';
  import Appearance from './Appearance.svelte';
  import Backups from './Backups.svelte';
  import FinishSetup from './FinishSetup.svelte';
  import Icon from './Icon.svelte';
  import IntegrationPage from './IntegrationPage.svelte';
  import Integrations from './Integrations.svelte';
  import Levels from './Levels.svelte';
  import Outbox from './Outbox.svelte';
  import Password from './Password.svelte';
  import PinnedTags from './PinnedTags.svelte';
  import Providers from './Providers.svelte';
  import RecoveryCodes from './RecoveryCodes.svelte';
  import Secrets from './Secrets.svelte';
  import Sessions from './Sessions.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import SharedCalendar from './SharedCalendar.svelte';
  import SharedCalendars from './SharedCalendars.svelte';
  import SharedLinks from './SharedLinks.svelte';
  import SkillPage from './SkillPage.svelte';
  import Skills from './Skills.svelte';
  import Targets from './Targets.svelte';

  /** onLogout: App's logout, which warns first when changes haven't synced. onWalkthrough: App opens that
   *  screen of the walkthrough again, from Setup's checklist, and comes back here once it's left: `returned` is
   *  that step until Setup has put the focus back (onReturned). */
  let { onLogout, onWalkthrough, returned, onReturned, hash = '#/settings' }: {
    onLogout: () => void; onWalkthrough: (steps: Step[], step: StepName) => void; returned?: StepName; onReturned: () => void; hash?: string;
  } = $props();
  const wide = new MediaQuery('(min-width: 700px)', true);
  // An old link shows its new page from the start (App replaces the address): never the old one, mounted for a moment.
  const route = $derived(settingsRoute(settingsRedirect(hash) ?? hash));
  const section = $derived(route.section ?? (wide.current ? FIRST : null));
  const detail = $derived(route.id === null ? null : `${route.section}/${route.id}`);
  let pane = $state<HTMLElement>();
  let cards = $state<ReturnType<typeof Providers>>(); // Providers' cards, for Add a provider
  // The walkthrough's steps, for Setup's checklist and the quiet count of what's left beside it in the nav. Read
  // as Settings opens, so they're current again after a screen the checklist opened (App shows it in place of Settings),
  // and again each time Setup is opened from another section: what's done is read from the server (the Reader's mailbox
  // confirmed on the Reader's settings, a backup made), and Settings stays mounted between its sections.
  let toDo = $state(0);
  function read() {
    const steps = api.get<{ steps: Step[] }>('/walkthrough').then((w) => known(w.steps));
    steps.then((s) => (toDo = left(s).length), () => {}); // not read: no count; Setup says so
    return steps;
  }
  let progress = $state(read());
  let shown = untrack(() => section); // the section the steps were last read for, so opening Settings on Setup reads once
  $effect(() => {
    const now = section;
    if (now === 'setup' && shown !== 'setup') progress = read();
    shown = now;
  });

  // Another page starts at its top; another tab of the same agent doesn't.
  $effect(() => {
    void [section, detail];
    pane?.scrollTo(0, 0);
  });

</script>

<div class="settings" class:index={!section}>
  <nav class="snav" aria-label="Settings">
    {#if !wide.current}<h1>Settings</h1>{/if}
    {#each GROUPS as g (g.label)}
      <p class="label" id="group-{g.label}">{g.label}</p>
      <ul aria-labelledby="group-{g.label}">
        {#each g.items as item (item.id)}
          <li>
            <a href="#/settings/{item.id}" class:on={section === item.id} aria-current={section === item.id ? (route.id === null ? 'page' : 'location') : undefined}>
              <span class="text">{item.label}</span>
              <!-- What's held is counted in the Inbox only: Approval rules carries the stop alone. -->
              {#if item.id === 'approvals' && gateway.stopped}<span class="badge stopped" title="All outgoing agent messages and GitHub actions are stopped">Stopped</span>{/if}
              {#if item.id === 'setup' && toDo}<span class="left">{toDo} left</span>{/if}
              {#if item.id === 'sources' && integrations.attention}<span class="badge attention" aria-label="{integrations.attention} need attention">{integrations.attention}</span>{/if}
              {#if item.id === 'memory' && suggestions.waiting}<span class="badge held" aria-label="{suggestions.waiting} suggestion{suggestions.waiting === 1 ? '' : 's'} waiting">{suggestions.waiting}</span>{/if}
              <span class="chev"><Icon name="caret" size={16} /></span>
            </a>
          </li>
        {/each}
      </ul>
    {/each}
    <button class="btn quiet logout" onclick={onLogout}>Log out {session.username}</button>
  </nav>

  {#if section}
    <div class="pane" bind:this={pane}>
      <div class="content">
        {#if !wide.current && route.id === null}<a class="back" href="#/settings"><Icon name="caret" size={14} />Settings</a>{/if}
        {#if route.id !== null}
          {#key detail}
            {#if section === 'agents'}<AgentPage id={route.id} tab={route.tab ?? 'profile'} />
            {:else if section === 'channels'}<AccountPage id={route.id} message={route.message} />
            {:else if section === 'shared'}<SharedCalendar id={route.id} />
            {:else if section === 'skills'}<SkillPage id={route.id as number} />
            {:else}<IntegrationPage id={route.id} preset={route.kind} />{/if}
          {/key}
        {:else if section === 'version'}<AboutApp />
        {:else if section === 'appearance'}<Appearance />
        {:else if section === 'backups'}<Backups />
        {:else if section === 'setup'}<FinishSetup {progress} onOpen={onWalkthrough} {returned} {onReturned} />
        {:else if section === 'addresses'}<Addresses />
        {:else if section === 'tags'}<PinnedTags />
        {:else if section === 'password'}<Password />
        {:else if section === 'sessions'}<Sessions {onLogout} /><RecoveryCodes />
        {:else if section === 'sources'}<Integrations /><Targets />
        {:else if section === 'links'}<SharedLinks />
        {:else if section === 'shared'}<SharedCalendars />
        {:else if section === 'providers'}
          <section aria-labelledby="providers-h">
            <SettingsHead id="providers-h" title="Providers" lead="What your agents run on: a Claude or ChatGPT subscription, or an API key. Each agent picks one on its Profile, under Runs on.">
              <button type="button" class="btn" onclick={() => cards?.choose()}><Icon name="plus" size={15} />Add a provider</button>
            </SettingsHead>
            <Providers bind:this={cards} />
          </section>
        {:else if section === 'agents'}<Agents />
        {:else if section === 'channels'}<Accounts />
        {:else if section === 'skills'}<Skills />
        {:else if section === 'memory'}<AboutYou agent={route.agent ?? null} />
        {:else if section === 'levels'}<Levels />
        {:else if section === 'approvals'}<Outbox />
        {:else if section === 'secrets'}<Secrets />{/if}
      </div>
    </div>
  {/if}
</div>

<style>
  .settings { height: 100%; min-height: 0; display: grid; grid-template-columns: 200px minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); }
  .snav { display: flex; flex-direction: column; padding: var(--s6) var(--s2) var(--s4); border-right: 1px solid var(--line); overflow: auto; }
  .snav .label { margin: var(--s5) var(--s2) var(--s1); }
  .snav .label:first-of-type { margin-top: 0; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
  ul a { height: 32px; display: flex; align-items: center; gap: var(--s2); padding: 0 var(--s2); border-radius: var(--radius); color: var(--ink-2); text-decoration: none; }
  ul a:hover { background: var(--hover); color: var(--ink); }
  ul a.on { background: var(--hover); color: var(--ink); font-weight: 600; }
  .text { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .chev { display: none; color: var(--ink-3); }
  .badge { min-width: 18px; height: 18px; padding: 0 5px; display: grid; place-items: center; border-radius: 9px; font-size: var(--fs-xs); font-weight: 700; }
  .badge.held, .badge.attention { background: var(--warn); color: var(--bg); } /* docs/UI.md rule 4: attention is amber */
  .badge.stopped { background: var(--danger); color: #fff; }
  .left { font-size: var(--fs-xs); color: var(--ink-3); white-space: nowrap; } /* quiet: not attention, nothing amber */
  /* flex-shrink 0: its overflow (for the ellipsis) lets a flex item shrink below its content, so a nav taller than the
     window squeezed it to 20px, under WCAG 2.2's 24px target */
  .logout { flex-shrink: 0; margin-top: auto; justify-content: flex-start; width: 100%; padding: 0 var(--s2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .snav h1 { font-size: var(--fs-xl); font-weight: 700; letter-spacing: -0.01em; margin: 0 0 var(--s5); }

  /* The pane scrolls, so a page's sticky parts (an agent's tabs and save bar) stick to it. */
  .pane { min-width: 0; overflow: auto; }
  .content { max-width: calc(720px + 2 * var(--s6)); padding: var(--s6) var(--s6) var(--s7); }
  .back { display: inline-flex; align-items: center; gap: 2px; min-height: 32px; margin: calc(-1 * var(--s2)) 0 var(--s2); color: var(--ink-2); text-decoration: none; font-size: var(--fs-sm); }
  .back :global(svg) { transform: rotate(180deg); }

  @media (max-width: 899px) {
    .settings { grid-template-columns: 168px minmax(0, 1fr); }
    .content { padding: var(--s5) var(--s5) var(--s7); }
  }
  /* A phone: the nav is the index page, a list of 44px rows; a page replaces it. */
  @media (max-width: 699px) {
    .settings { display: block; }
    .settings:not(.index) .snav { display: none; }
    .snav { height: 100%; padding: var(--s5) var(--s4) var(--s4); border-right: 0; }
    .snav .label { margin: var(--s5) 0 var(--s1); }
    ul { gap: 0; border-top: 1px solid var(--line); }
    ul a { height: 44px; padding: 0; border-radius: 0; border-bottom: 1px solid var(--line); color: var(--ink); }
    ul a.on { background: none; font-weight: 400; }
    .chev { display: block; }
    .logout { margin-top: var(--s5); padding: 0; height: 44px; color: var(--ink-2); }
    .pane { height: 100%; }
    .content { padding: var(--s4) var(--s4) var(--s7); }
  }
</style>
