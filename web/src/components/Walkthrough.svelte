<script lang="ts">
  // The walkthrough after the account: About you, then Done with a first goal. One task per screen;
  // each says what it's for, how long it takes and whether it can be changed later, and has Skip for now. Leaving a
  // screen keeps it done or skipped on the server (lib/walkthrough.ts), so App opens this at the first screen still to
  // do, after any login on any device, and not once each is one or the other. About you writes where loam keeps these
  // already: the name and what to call you into USER.md, the zone into the timezone setting (or shows the one the
  // environment sets, ADR 0059). An item of Settings' checklist only (your calendar, your mail, the Reader's mailbox, your
  // notes, agents, backups) opens here too, from Setup alone: its screen is a component of its own (CalendarStep.svelte,
  // MailStep.svelte, ReaderInboxStep.svelte, NotesStep.svelte, AgentsStep.svelte, Backups.svelte), and it's never one of
  // the walkthrough's steps.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import { ZONES } from '../lib/format';
  import { loadMe } from '../lib/session.svelte';
  import { aboutYouOf, edits, inWalkthrough, known, nextStep, suggestedZone, withAboutYou, type AboutYou, type Step, type StepName } from '../lib/walkthrough';
  import AgentsStep from './AgentsStep.svelte';
  import AuthFrame from './AuthFrame.svelte';
  import Backups from './Backups.svelte';
  import CalendarStep from './CalendarStep.svelte';
  import MailStep from './MailStep.svelte';
  import NotesStep from './NotesStep.svelte';
  import ReaderInboxStep from './ReaderInboxStep.svelte';

  /** start: the screen to open, from Settings' checklist (FinishSetup); else the first still to do. onLogin: the session
   *  ended meanwhile (a 401): the login, after which the walkthrough goes on where it was. */
  let { steps, start, onDone, onLogin }: { steps: Step[]; start?: StepName; onDone: () => void; onLogin: () => void } = $props();

  type Zone = { timezone: string; from_environment: boolean };
  type UserMd = { body: string; etag: string };

  // svelte-ignore state_referenced_locally
  let progress = $state(steps);
  // svelte-ignore state_referenced_locally
  let at = $state<StepName>(start ?? nextStep(steps) ?? 'first_goal');
  let loaded = $state(false);
  let about = $state({ name: '', address: '' });
  let shown: AboutYou = { name: '', address: '' }; // what the fields showed of USER.md: only what you change is written
  let zone = $state<Zone | null>(null); // null: not read, so the field is offered and the server decides
  let zoneName = $state('');
  let fromDevice = $state(false); // the zone filled in is this device's
  let goal = $state('');
  let added = false; // the goal is in: a retry of the step after it doesn't add it twice
  let error = $state('');
  let busy = $state(false);

  const aboutDone = $derived(progress.find((s) => s.step === 'about_you')?.state === 'done');
  const called = $derived(about.address.trim() || about.name.trim());
  const COPY: Record<StepName, { title: string; sub: string; meta: string }> = $derived({
    about_you: {
      title: 'About you',
      sub: 'Your name, what loam should call you, and your timezone. Agents you let see your private data read your name, and use it when they write to you. The timezone is loam’s clock: it decides what “today” is.',
      meta: 'Takes a minute · optional, so skip it if you like · change any of it later in Settings',
    },
    first_goal: {
      title: called ? `All set, ${called}` : 'All set',
      sub: 'Here’s what’s ready. Everything else is optional, and waits in Settings for when you want it.',
      meta: 'Takes a minute · optional, so skip it if you like · change or delete the goal any time',
    },
    calendar: {
      title: 'Your calendar',
      sub: 'Your events beside your goals, so you can plan around them. Agents you let see your calendar read them too.',
      meta: 'Takes two minutes · optional, so skip it if you like · remove it any time in Settings → Sources',
    },
    mail: {
      title: 'Your mail',
      sub: 'Your mailbox, so agents you allow can read your mail and act on it with you. loam only reads it: nothing is marked read, moved or sent.',
      meta: 'Takes two minutes · optional, so skip it if you like · remove it any time in Settings → Channels',
    },
    reader_inbox: {
      title: 'The Reader’s mailbox',
      sub: 'An address you subscribe newsletters with; loam reads them into the Reader. It should be a mailbox of its own, used for nothing else.',
      meta: 'Takes two minutes · optional, so skip it if you like · remove it any time in the Reader’s settings',
    },
    notes: {
      title: 'Your notes',
      sub: 'Write your notes in loam, in Markdown, linked to each other. Or connect the git repository you keep them in already: loam reads them from it, and writes the ones changed in loam back to it.',
      meta: 'Takes a moment · optional, so skip it if you like · a git repository can be removed any time in Settings → Sources',
    },
    agents: {
      title: 'Agents',
      sub: 'Agents take on tasks for you: they plan, look things up and write in loam, on your own Claude or ChatGPT subscription. Each run is in a locked-down container on the computer loam runs on.',
      meta: 'Takes a minute · optional, so skip it if you like · change your chief of staff later in Settings → Agents',
    },
    backups: {
      title: 'Backups',
      sub: 'loam copies your data every night into a folder on the computer it runs on. The last backup didn’t work, or none has yet: here’s how it went.',
      meta: 'Takes a minute · when and how many, any time in Settings → Backups',
    },
  });
  const order = $derived(inWalkthrough(progress).map((s) => s.step)); // the server's order, the checklist's own items left out
  const n = $derived(order.indexOf(at));

  onMount(async () => {
    const [file, z] = await Promise.all([api.get<UserMd>('/user-md').catch(() => null), api.get<Zone>('/timezone').catch(() => null)]);
    if (file) about = { ...(shown = aboutYouOf(file.body)) };
    zone = z;
    zoneName = suggestedZone(z?.timezone ?? 'UTC');
    fromDevice = zoneName !== (z?.timezone ?? 'UTC');
    loaded = true;
  });

  function fail(err: unknown) {
    if (err instanceof HttpError && err.status === 401) return onLogin();
    error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
  }

  /** This screen done or skipped, kept on the server; then the next still to do, or loam. */
  async function leave(step: StepName, state: 'done' | 'skipped') {
    progress = known((await api.put<{ steps: Step[] }>(`/walkthrough/${step}`, { state })).steps);
    const next = nextStep(progress);
    if (next) at = next;
    else onDone();
  }

  async function run(work: () => Promise<void>) {
    busy = true;
    error = '';
    try {
      await work();
    } catch (err) {
      fail(err);
    } finally {
      busy = false;
    }
  }

  const skip = (step: StepName) => run(() => leave(step, 'skipped'));

  function saveAbout(e: SubmitEvent) {
    e.preventDefault();
    void run(async () => {
      const name = zoneName.trim();
      if (!zone?.from_environment && name !== zone?.timezone) {
        zone = await api.put<Zone>('/timezone', { timezone: name });
        zoneName = zone.timezone;
        await loadMe().catch(() => {}); // "today" in the new zone, for the first goal
      }
      const change = edits(about, shown);
      if (Object.keys(change).length) {
        await writeUserMd(change);
        shown = { ...shown, ...change }; // written: a retry of the step after it doesn't write it again
      }
      await leave('about_you', 'done');
    });
  }

  /** Your changes into USER.md as it is now. Changed between the read and the write (an agent, another device): once
   *  more, over the text the 412 answers with. */
  async function writeUserMd(change: Partial<AboutYou>) {
    const put = (file: UserMd) => api.put('/user-md', { body: withAboutYou(file.body, change), etag: file.etag });
    try {
      await put(await api.get<UserMd>('/user-md'));
    } catch (err) {
      const now = err instanceof HttpError && err.status === 412 ? (err.body?.note as UserMd | undefined) : undefined;
      if (!now) throw err;
      await put(now);
    }
  }

  function addGoal(e: SubmitEvent) {
    e.preventDefault();
    void run(async () => {
      if (!added) await api.post('/goals', { title: goal.trim(), horizon: 'day', date: board.today() });
      added = true;
      await leave('first_goal', 'done');
    });
  }

  /** What About you set, in words: "your name, Sam Example; what to call you, Sam; your timezone, Europe/Berlin". */
  const setUp = $derived([
    about.name.trim() && `your name, ${about.name.trim()}`,
    about.address.trim() && `what to call you, ${about.address.trim()}`,
    zone && `your timezone, ${zone.timezone}`,
  ].filter(Boolean).join('; '));
</script>

<AuthFrame title={COPY[at].title} sub={COPY[at].sub}>
  {#if start}
    <p class="meta">{COPY[at].meta}</p><!-- one screen, opened from Settings → Setup: no place in a sequence -->
  {:else}
    <ol class="steps" aria-label="Walkthrough progress">
      {#each order as s, i}<li class:on={i <= n} aria-current={i === n ? 'step' : undefined}><span class="sr-only">{COPY[s].title}</span></li>{/each}
    </ol>
    <p class="meta">Step {n + 1} of {order.length} · {COPY[at].meta}</p>
  {/if}

  {#if !loaded}
    <p class="hint" role="status">Loading…</p>
  {:else if at === 'about_you'}
    <form onsubmit={saveAbout}>
      <label class="field"><span>Your name</span>
        <!-- svelte-ignore a11y_autofocus -->
        <input class="input" bind:value={about.name} autocomplete="name" maxlength="100" autofocus />
      </label>
      <label class="field"><span>What should loam call you?</span>
        <input class="input" bind:value={about.address} autocomplete="nickname" maxlength="100" aria-describedby="address-hint" />
      </label>
      <p class="hint" id="address-hint">A first name, a nickname, or how you like to be addressed. Left empty, your name is used.</p>
      {#if zone?.from_environment}
        <p class="notice">loam’s timezone is <strong>{zone.timezone}</strong>. It’s set on the computer loam runs on, so it can’t be changed here.</p>
      {:else}
        <label class="field"><span>Your timezone</span>
          <input class="input" list="walkthrough-zones" bind:value={zoneName} autocomplete="off" spellcheck="false" required maxlength="64" aria-describedby="zone-hint" />
        </label>
        <datalist id="walkthrough-zones">{#each ZONES as z (z)}<option value={z}></option>{/each}</datalist>
        <p class="hint" id="zone-hint">{fromDevice ? 'Filled in from this device. ' : ''}A place’s zone, like Europe/Berlin or America/New_York, or UTC.</p>
      {/if}
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" disabled={busy} onclick={() => skip('about_you')}>Skip for now</button>
        <button class="btn primary" disabled={busy}>{busy ? 'Saving…' : 'Save and continue'}</button>
      </div>
    </form>
  {:else if at === 'calendar'}
    <CalendarStep onConnected={() => run(() => leave('calendar', 'done'))} onSkip={() => skip('calendar')} {onLogin} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if at === 'mail'}
    <MailStep onConnected={() => run(() => leave('mail', 'done'))} onSkip={() => skip('mail')} {onLogin} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if at === 'reader_inbox'}
    <ReaderInboxStep onConnected={() => run(() => leave('reader_inbox', 'done'))} onSkip={() => skip('reader_inbox')} {onLogin} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if at === 'notes'}
    <NotesStep onConnected={() => run(() => leave('notes', 'done'))} onSkip={() => skip('notes')} {onLogin} onLeave={onDone} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if at === 'agents'}
    <AgentsStep onDone={() => run(() => leave('agents', 'done'))} onSkip={() => skip('agents')} {onLogin} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if at === 'backups'}
    <!-- done or not is how the last backup went (loam.backups.state), never what's kept here -->
    <Backups step={{ onDone: () => skip('backups'), onLogin }} />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else}
    <ul class="summary" aria-label="What’s set up">
      <li><strong>Set up:</strong> your account, your authenticator app and your recovery codes.</li>
      {#if aboutDone}
        <li><strong>Set up:</strong> {setUp || 'About you, left empty'}.</li>
      {:else}
        <li><strong>Skipped:</strong> About you. It waits in Settings → Setup, with anything else left to set up.</li>
      {/if}
    </ul>
    <form onsubmit={addGoal}>
      <label class="field"><span>Your first goal, for today</span>
        <!-- svelte-ignore a11y_autofocus -->
        <input class="input" bind:value={goal} maxlength="500" placeholder="Water the plants" autofocus required aria-describedby="goal-hint" />
      </label>
      <p class="hint" id="goal-hint">A goal is anything you want to get done. It appears in the Day column, where you can change it, tick it off or delete it.</p>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" disabled={busy} onclick={() => skip('first_goal')}>Skip for now</button>
        <button class="btn primary" disabled={busy}>{busy ? 'Adding…' : 'Add goal'}</button>
      </div>
      <p class="hint">Calendars, mail, notes and AI agents are optional: connect them whenever you like, in Settings → Sources and Settings → Agents.</p>
    </form>
  {/if}
</AuthFrame>

<style>
  .steps { display: flex; gap: 6px; list-style: none; padding: 0; margin: 0 0 var(--s2); }
  .steps li { height: 3px; flex: 1; border-radius: 2px; background: var(--line-strong); }
  .steps li.on { background: var(--accent); }
  .meta { margin: 0 0 var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  form { display: grid; gap: var(--s4); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  form .hint { margin-top: calc(-1 * var(--s2)); }
  form .hint:last-child { margin-top: 0; }
  .notice { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .summary { margin: 0 0 var(--s5); padding-left: var(--s4); display: grid; gap: var(--s2); font-size: var(--fs-sm); color: var(--ink-2); overflow-wrap: anywhere; }
  .summary strong { color: var(--ink); font-weight: 600; }
</style>
