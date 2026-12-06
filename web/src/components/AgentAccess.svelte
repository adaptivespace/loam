<script lang="ts">
  // An agent's Access tab: what it may do, in groups. loam data (its scopes), Channels (a grant per
  // gateway account and its hourly limit), Built-in tools and Runs (its daily caps, cost limit and transcripts, on a
  // Schedule tab until a later change removed the schedule; and its memory switch, ADR 0063 4a′) are part of the page's draft (AgentPage owns it); the allowlist is not
  // part of a version and saves at once. Skills are part of the draft too, from your library (AgentPage loads it).
  // At the top, "What assistant can do": the draft in plain words (lib/agents capabilities).
  // Each warning sits next to the setting that causes it.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { aboveClearance, actNote, privateGoalsNote, capabilities, codexProblem, costLimitNote, definitionLevel, definitionOf, EGRESS, githubReach, OWN_START, onChatGPT, profileNeed, RUNTIMES, skillsNote,
    LEVEL_NAMES, SOURCE_LEVELS, TOOLS, withGitHubGrant, withGrant, withRepo, withVaultGrant, writeRefused, type Agent, type AgentForm, type GitHubLevel,
    type GitHubRepo, type Levelled, type OwnLevels, type SkillTarget, type Tool, type VaultLevel } from '../lib/agents';
  import { board } from '../lib/board.svelte';
  import { fileSize } from '../lib/format';
  import { gateway, type Account, type Recipient } from '../lib/gateway.svelte';
  import { github } from '../lib/github.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { vaults } from '../lib/vaults.svelte';
  import GrantControl from './GrantControl.svelte';

  let { form = $bindable(), item, restricted, skills = [], needs = [], own = OWN_START, profileHeld = false }:
    { form: AgentForm; item: Agent | null; restricted: string; skills?: SkillTarget[]; needs?: Levelled[]; own?: OwnLevels; profileHeld?: boolean } = $props();
  // Clearance (ADR 0066): what it reads, against it. One above it reads nothing (a source raised since: dormant), and the
  // definition can't be saved until its clearance is raised or that is left out.
  const CLEARANCE_SAID: Record<string, string> = {
    standard: 'Standard: reads only standard data, which isn’t sensitive.', restricted: 'Restricted: reads restricted data too, which is sensitive, but others may read it.',
    private: 'Private: reads private data too, which only you read.' };
  const over = $derived(needs.filter((n) => aboveClearance(n.level, form.clearance)));
  const saved = $derived(item && item.clearance !== form.clearance ? item.clearance : null);

  const who = $derived(form.name.trim() || 'this agent');
  // GitHub: no access, every repository switched on (now and later), or some of them, picked below.
  const githubOn = (id: number) => form.githubGrants.find((g) => g.account_id === id);
  const reposOf = (id: number) => github.repos.filter((r) => r.account_id === id);
  const READERS: Record<GitHubRepo['level'], string> = { standard: 'Standard (public)', restricted: 'Restricted', private: 'Private' };
  function setGitHub(id: number, choice: string) {
    const was = githubOn(id);
    const repos = choice === 'some' ? (was?.repos ?? reposOf(id).map((r) => r.id)) : null; // some: start from every one, untick the rest
    form.githubGrants = withGitHubGrant(form.githubGrants, id, choice ? { account_id: id, level: was?.level ?? 'read', repos } : null);
  }
  const setLevel = (id: number, level: GitHubLevel) => (form.githubGrants = withGitHubGrant(form.githubGrants, id, { ...githubOn(id)!, level }));
  // The level the draft reads at (ADR 0066): it writes only to destinations at that level or above, so each vault and
  // repository below it says so before you save.
  // Your profile counts too, once it's handed to it (`profileNeed`): an agent cleared for it reads it.
  const reads = $derived([...needs, ...profileNeed(own, form.clearance, profileHeld)]);
  const at = $derived(definitionLevel(reads));
  const summary = $derived(capabilities(definitionOf(form), gateway.accounts, item?.id ?? null, vaults.list, github, reads));
  const notesOf = (id: number) => githubReach(form.githubGrants.filter((g) => g.account_id === id), github.repos)
    .map((r) => actNote(at, githubOn(id), r)).filter(Boolean);
  const vaultLevel = (id: number) => form.vaultGrants.find((g) => g.vault_id === id)?.level ?? '';
  const grantOn = (a: Account) => form.grants.find((g) => g.account_id === a.id);
  const toggleTool = (t: Tool, on: boolean) => (form.tools = on ? [...form.tools, t] : form.tools.filter((x) => x !== t));
  const toggleSkill = (id: number, on: boolean) => (form.skills = on ? [...form.skills, id] : form.skills.filter((x) => x !== id));
  const skilled = $derived(skillsNote(form.skills, skills, form.tools));

  // The allowlist, saved at once. Its controls sit inside the draft's form, so Enter and the buttons are
  // handled here rather than by a form of its own.
  let allowlist = $state<Recipient[]>([]);
  let channel = $state('');
  let address = $state('');
  let saving = $state(false);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const loadAllowlist = async () => {
    if (item) allowlist = (await api.get<{ recipients: Recipient[] }>(`/recipients?agent_id=${item.id}`)).recipients;
  };
  onMount(() => {
    channel = gateway.channels[0] ?? '';
    void loadAllowlist().catch(fail);
  });
  $effect(() => {
    if (!channel && gateway.channels.length) channel = gateway.channels[0];
  });

  async function allowed(fn: () => Promise<unknown>) {
    if (saving) return;
    saving = true;
    try {
      await fn();
      await loadAllowlist();
    } catch (err) {
      fail(err);
    } finally {
      saving = false;
    }
  }
  function allow() {
    if (!address.trim()) return;
    void allowed(async () => {
      await api.post('/recipients', { agent_id: item!.id, channel, address: address.trim() });
      address = '';
    });
  }
</script>

<section class="summary" aria-labelledby="can-h">
  <h2 id="can-h">What {who} can do</h2>
  <ul>{#each summary as line (line)}<li>{line}</li>{/each}</ul>
</section>

<fieldset class="group">
  <legend>Clearance</legend>
  <div class="scopes" role="radiogroup" aria-label="Clearance">
    {#each SOURCE_LEVELS as l (l)}<label><input type="radio" name="clearance" value={l} bind:group={form.clearance} /> {LEVEL_NAMES[l]}</label>{/each}
  </div>
  <p class="hint">{CLEARANCE_SAID[form.clearance]} {who[0].toUpperCase() + who.slice(1)} reads nothing above it. It gets what loam knows of you (USER.md, its view of you in Honcho) at {own.profile_read} and above.
    Changing it, either way, takes the 6-digit code.{#if saved} Saved as {saved}.{/if}</p>
  {#if privateGoalsNote(form.clearance, form.reads, form.vaultGrants.length)}<p class="hint">{privateGoalsNote(form.clearance, form.reads, form.vaultGrants.length)}</p>{/if}
  {#if needs.length}
    <ul class="plain needs" aria-label="What it reads">
      {#each needs as n (n.name)}<li class:over={aboveClearance(n.level, form.clearance)}>{`${n.name}: ${n.level}${aboveClearance(n.level, form.clearance) ? ' · above its clearance: it reads nothing there' : ''}`}</li>{/each}
    </ul>
  {/if}
  {#if over.length}<p class="notice warn" role="status">{over.length === 1 ? `${over[0].name} is` : 'These are'} above its clearance: raise it, or leave {over.length === 1 ? 'it' : 'them'} out, to save.</p>{/if}
</fieldset>

<fieldset class="group">
  <legend>loam data</legend>
  <div class="scopes">
    <label>Read <select class="input" bind:value={form.reads} aria-label="Read">
      <option value="">nothing</option><option value="assigned">its own goals</option><option value="read">all goals</option>
    </select></label>
    <label><input type="checkbox" bind:checked={form.write} /> Write</label>
    <label class:off={!form.write} title="Create, change and delete events in calendars loam may write to"><input type="checkbox" bind:checked={form.calendar} disabled={!form.write} /> Calendar events</label>
    <label class:off={form.reads !== 'read'} title="See your contacts, and with Write add and change them; needs Read all goals"><input type="checkbox" bind:checked={form.contacts} disabled={form.reads !== 'read'} /> Contacts</label>
    <label class:off={!form.reads && !form.write} title="Read your library: articles, newsletters and highlights; never change it. The Desk's pages are built with it too"><input type="checkbox" bind:checked={form.reading} disabled={!form.reads && !form.write} /> Reading</label>
  </div>
  {#if restricted}
    <p class="notice warn" role="status">{restricted} loam counts your goals and reading as {own.goals === own.reading ? own.goals : `${own.goals} and ${own.reading}`}, and contacts as {own.contacts} (Settings → Who can see what). For an agent that writes to other people, let it read only its own goals.</p>
  {/if}
  <p class="hint">Every token of {who} gets these at its next request.</p>
  <details class="how">
    <summary>How this works</summary>
    <p><b>Read</b> lists and fetches: all goals, comments, files and calendar events, or only its own goals (assigned to it, or that it created), their steps, comments and files, and the goals it’s mentioned on. Assigning a goal shares it with the agent to work on; mentioning the agent shares that goal to read and comment on, not its steps.</p>
    <p><b>Write</b> creates, changes and deletes; a write-only agent gets back only ids, never your goals, and an agent that reads only its own goals writes only to those, and comments where it’s mentioned. Reading only its own goals needs Write, to report back.</p>
    <p><b>Calendar events</b> lets it also write to calendars set to read and write, and change only the events loam made.</p>
    <p><b>Contacts</b> lets it see your contacts, other people’s details, and with Write add contacts and history entries; it never deletes one.</p>
    <p><b>Reading</b> lets it read your library, the documents’ text and your highlights, with Read or with Write alone; it never highlights, notes or archives.</p>
  </details>
</fieldset>

<fieldset class="group">
  <legend>Channels</legend>
  {#if !gateway.accounts.length}
    <p class="hint">No accounts yet: add one in <a href="#/settings/channels">Settings → Channels</a>. A grant lets it read, draft or send through loam, without ever holding the account’s credentials.</p>
  {:else}
    <ul class="grants">
      {#each gateway.accounts as a (a.id)}
        <li>
          <GrantControl account={a} agentId={item?.id ?? null} grant={grantOn(a)} onchange={(g) => (form.grants = withGrant(form.grants, a.id, g))}>
            {#snippet who()}<span class="who"><span class="name">{a.name}</span><span class="kind">{a.type === 'agent' ? `${a.agent}’s own` : a.type}{a.enabled ? '' : ', switched off'} · {a.level}</span></span>{/snippet}
          </GrantControl>
        </li>
      {/each}
    </ul>
    <label class="field rate"><span>Messages per hour, per channel</span>
      <input class="input narrow" type="number" min="1" max="1000" step="1" bind:value={form.maxSends} required aria-label="Messages per hour" />
      <span class="hint">More than this in an hour wait for your approval.</span></label>
    <details class="how">
      <summary>How this works</summary>
      <p>Read lets it read the account; Draft makes every message wait for you; Send sends to its allowlist and holds the rest for you. A grant can be narrowed to some of an account’s folders, teams or channels, and it can do the lower of its grant and the account’s ceiling (set on the account’s page).</p>
      <p>Besides the hourly limit, recipients not on its allowlist and everything from a draft grant wait for you in your Inbox.</p>
      <p>Every agent’s grants on every account, side by side: <a href="#/settings/levels">Settings → Who can see what</a>.</p>
    </details>
  {/if}
</fieldset>

<fieldset class="group">
  <legend>Vaults</legend>
  {#if !vaults.list.length}
    <p class="hint">No vaults yet: add one in <a href="#/settings/sources">Settings → Sources</a>. A grant lets it read, or read and write, a vault’s notes through loam, without ever touching git or GitHub.</p>
  {:else}
    <ul class="grants">
      {#each vaults.list as v (v.id)}
        <li>
          <div class="vault">
            <span class="who"><span class="name">{v.name}</span><span class="kind">{v.source_level}{v.level === 'read' ? ', loam only reads it' : ''} · {v.note_count} notes</span></span>
            <select class="input narrow" value={vaultLevel(v.id)} aria-label="Access to {v.name}"
              onchange={(e) => (form.vaultGrants = withVaultGrant(form.vaultGrants, v.id, e.currentTarget.value as VaultLevel | ''))}>
              <option value="">no access</option><option value="read">read</option>
              <option value="write" disabled={v.level !== 'write'}>read and write</option>
            </select>
          </div>
          {#if writeRefused(at, vaultLevel(v.id), v)}
            <p class="hint">{who} reads {at} data, and {v.name} is {v.source_level}: a run writes here only until it reads something above {v.source_level}, and {who}’s own token outside a run never does.</p>
          {/if}
        </li>
      {/each}
    </ul>
    <details class="how">
      <summary>How this works</summary>
      <p>Read lets it list, search and read the vault’s notes, never those in its hidden paths. Write also lets it create and change notes: each change is a commit by “loam ({who})” that you see in the vault’s history; append-only notes, such as a log, only take additions at their end. Renaming and deleting notes are yours alone.</p>
      <p>A private or restricted vault counts like your goals: a run that has read it sends only to you. A run writes only to vaults at the level of what it has read or above: one that has read restricted data writes to restricted and private vaults; one that has read private data, only to private ones. Its own token outside a run writes as if it had read everything it reads. A write to a lower one is refused.</p>
    </details>
  {/if}
</fieldset>

<fieldset class="group">
  <legend>GitHub</legend>
  {#if !github.accounts.length}
    <p class="hint">No GitHub accounts yet: add one in <a href="#/settings/sources">Settings → Sources</a>. A grant lets it read issues, pull requests, their diffs and CI through loam, without ever holding the token.</p>
  {:else}
    <ul class="grants">
      {#each github.accounts as a (a.id)}
        {@const g = githubOn(a.id)}
        {@const repos = reposOf(a.id)}
        <li>
          <div class="vault">
            <span class="who"><span class="name">{a.name}</span><span class="kind">{a.login}{a.enabled ? '' : ', switched off'} · {repos.length} {repos.length === 1 ? 'repository' : 'repositories'} switched on</span></span>
            <select class="input wide" value={g ? (g.repos ? 'some' : 'all') : ''} aria-label="Access to {a.name}" onchange={(e) => setGitHub(a.id, e.currentTarget.value)}>
              <option value="">no access</option><option value="all">read every repository</option>
              <option value="some" disabled={!repos.length && !g?.repos}>read some</option>
            </select>
            {#if g}
              <select class="input" value={g.level} aria-label="Level on {a.name}" onchange={(e) => setLevel(a.id, e.currentTarget.value as GitHubLevel)}>
                <option value="read">read</option><option value="act">read and act</option>
              </select>
            {/if}
          </div>
          {#if g?.repos}
            <fieldset class="repos">
              <legend class="sr-only">Repositories {who} may read on {a.name}</legend>
              {#each repos as r (r.id)}
                <label><input type="checkbox" checked={g.repos.includes(r.id)} onchange={(e) => (form.githubGrants = withGitHubGrant(form.githubGrants, a.id, withRepo(g, r.id, e.currentTarget.checked)))} />
                  <span class="mono">{r.name}</span><span class="kind">{READERS[r.level]}{r.archived ? ', archived' : ''}</span></label>
              {/each}
              {#if !g.repos.length}<p class="notice warn" role="status">Pick at least one, or read every repository.</p>{/if}
            </fieldset>
          {/if}
          {#if g?.level === 'act'}<p class="hint">Every write it asks for waits for you in your Inbox: allow it once, allow its kind always on that repository, or refuse it. What you allowed always is listed on {a.name}’s page under Settings → Sources.</p>{/if}
          {#each notesOf(a.id) as said (said)}<p class="hint">{said}</p>{/each}
        </li>
      {/each}
    </ul>
    <details class="how">
      <summary>How this works</summary>
      <p>Read lets it read, through loam, whatever the account’s token may read in those repositories: issues and pull requests with their comments, diffs, reviews and CI, and files, commits, branches and releases. Give the token whatever you want agents to read, Metadata at least, and nothing more: the token decides. It never holds the token, never reaches GitHub itself, and can’t comment, review or change anything there. It reads only the repositories you switched on for the account; every repository includes those you switch on later.</p>
      <p>A private or restricted repository counts like your goals: a run that has read one sends only to you. loam asks GitHub before each read, so a repository made private since its last check counts from that moment, and one above this agent’s clearance is refused.</p>
      <p>Read and act lets it make any write the token may make in those repositories, as you, under your name, with nothing on GitHub saying an agent wrote it: comment, open issues, label, review pull requests (Comment, Approve or Request changes), and, if the token may, commit files, merge, or delete a branch. The token decides what it can do: give it only what you want agents to do. Every write waits for you in your Inbox, where you allow it once, allow its kind always (on that repository, for this agent: it takes your 6-digit code), or refuse it. An allowed kind still waits for you when its text has a command for a bot, a link elsewhere, an @mention or a hidden character. It adds only labels a repository has already, and reviews only the commit it read. It writes only to repositories at the level it reads at or above: one that reads restricted data writes to a repository others read, whatever else restricted it reads; anything private it reads stops that.</p>
    </details>
  {/if}
</fieldset>

{#if item && gateway.channels.length}
  <fieldset class="group" aria-describedby="allow-note">
    <legend>Allowlist</legend>
    <p class="hint" id="allow-note">Who {item.name} may send to without your approval, per channel. <strong>Saved at once</strong>, not as a version.</p>
    <ul class="plain">
      {#each allowlist as r (r.id)}
        <li><span class="mono">{r.address}</span><span class="muted">{r.channel}</span>
          <button type="button" class="btn quiet small" onclick={() => allowed(() => api.del(`/recipients/${r.id}`))} disabled={saving} aria-label="Remove {r.address}">Remove</button></li>
      {:else}
        <li class="muted">Nobody yet: everything to anyone but you waits for your approval.</li>
      {/each}
    </ul>
    <div class="add">
      <select class="input narrow" bind:value={channel} aria-label="Channel">{#each gateway.channels as c (c)}<option value={c}>{c}</option>{/each}</select>
      <input class="input" bind:value={address} placeholder="ana@example.org" aria-label="Address" autocomplete="off"
        onkeydown={(e) => e.key === 'Enter' && (e.preventDefault(), allow())} />
      <button type="button" class="btn" onclick={allow} disabled={saving || !address.trim()}>Add</button>
    </div>
    <details class="how">
      <summary>How this works</summary>
      <p>You are always allowed. An agent that reads restricted or private data sends only to you, whatever is here.</p>
    </details>
  </fieldset>
{/if}

<fieldset class="group">
  <legend>Built-in tools</legend>
  <div class="tools">
    {#each TOOLS as [t, label] (t)}
      <label><input type="checkbox" checked={form.tools.includes(t)} onchange={(e) => toggleTool(t, e.currentTarget.checked)} /> {label}</label>
    {/each}
  </div>
  {#if onChatGPT(form.runtime) && form.tools.includes('bash')}
    <p class="notice warn" role="status">With Shell, this agent can read your ChatGPT conversation history, shared links and profile: the ChatGPT login its run gets opens them on chatgpt.com, the one site its runner reaches (scripts/openai-reach.sh checked it, ADR 0006). Tick Shell only for an agent you’d trust with that.</p>
  {/if}
  {#if form.runtime === 'codex' && codexProblem(form.tools, form.skills.length > 0)}
    <p class="notice warn" role="status">{codexProblem(form.tools, form.skills.length > 0)}</p>
  {/if}
  <p class="hint">What its runtime may use during a run; anything not ticked is denied.</p>
  <details class="how">
    <summary>How this works</summary>
    <p>Runs are headless: nothing can stop to ask. Shell can reach anything the runner can, so it isn’t a boundary on its own.</p>
    <p>It reaches loam during a run through loam’s own tools, whatever is ticked here: its inbox, goals, comments and calendar events, as far as its loam access allows, as the “loam API” note loam adds after its soul explains. It needs Shell only to download goals’ files beyond its task’s, or to attach files, with curl.</p>
  </details>
</fieldset>

<fieldset class="group">
  <legend>Skills</legend>
  {#if !skills.length}
    <p class="hint">No skills yet: import one in <a href="#/settings/skills">Settings → Skills</a>. A skill is instructions, and the files beside them, that {who} uses when its task calls for it.</p>
  {:else}
    <ul class="skills">
      {#each skills as s (s.id)}
        <li><label><input type="checkbox" checked={form.skills.includes(s.id)} onchange={(e) => toggleSkill(s.id, e.currentTarget.checked)} />
          <span class="who"><span class="name">{s.name}</span><span class="kind">v{s.version} · {fileSize(s.size)} · {s.file_count} file{s.file_count === 1 ? '' : 's'}{s.has_scripts ? ' · scripts' : ''}</span>
            <span class="kind">{s.description}</span></span></label></li>
      {/each}
    </ul>
    <p class="hint">{form.skills.length ? `${skills.filter((s) => form.skills.includes(s.id)).length} assigned, ${fileSize(skilled.size)} in all, handed to each run at their latest version.` : 'None assigned.'}</p>
    {#if skilled.needRead.length}
      <p class="notice warn" role="status">{skilled.needRead.join(', ')}: {skilled.needRead.length === 1 ? 'its' : 'their'} other files need Read files. Without it, {who} gets only {skilled.needRead.length === 1 ? 'its' : 'each one’s'} SKILL.md.</p>
    {/if}
    {#if skilled.needBash.length}
      <p class="notice warn" role="status">{skilled.needBash.join(', ')}: {skilled.needBash.length === 1 ? 'its' : 'their'} scripts run only with bash (Shell). Without it, {who} uses {skilled.needBash.length === 1 ? 'it' : 'them'} as text only.{onChatGPT(form.runtime) ? ' With Shell it can also read your ChatGPT history (ADR 0006).' : ''}
        <button type="button" class="link" onclick={() => toggleTool('bash', true)}>Grant bash</button></p>
    {/if}
  {/if}
  <details class="how">
    <summary>How this works</summary>
    <p>Each run gets the latest version of each skill ticked here, recorded with the run: its Runs tab shows which it had and which it used. Its runtime sees only these, by name, and none of its own.</p>
    <p>A skill is instructions {who} follows, as its soul is: it adds no tool, no access and no host. Its hooks and inline commands never run; its scripts run only with Shell, on the runner’s python3 or node, and reach what Shell reaches.</p>
  </details>
</fieldset>

<fieldset class="group">
  <legend>Network</legend>
  <p class="net">During a run {who} reaches loam and <span class="mono">{EGRESS[form.runtime].join(', ')}</span>, {RUNTIMES.find(([r]) => r === form.runtime)?.[1]}’s model provider. Nothing else: the runner’s egress proxy refuses every other host, whatever its tools.</p>
  {#if form.tools.includes('webfetch')}
    <p class="notice warn" role="status">Web fetch reaches only those hosts in the runner: any other site is refused.</p>
  {/if}
  <details class="how">
    <summary>How this works</summary>
    <p>Each runtime’s runners sit on a network of their own, with loam and an egress proxy that lets through HTTPS to that runtime’s provider and nothing else, not even names to look up. That holds even for an agent allowed Shell; <span class="mono">scripts/runner-check.sh</span> proves it on the server.</p>
    <p>Other hosts per agent aren’t possible yet: every agent of a runtime reaches the same ones.</p>
  </details>
</fieldset>

<fieldset class="group">
  <legend>Runs</legend>
  <label class="field"><span>Runs per day</span>
    <input class="input narrow" type="number" min="1" max="1000" step="1" bind:value={form.maxRuns} required aria-label="Runs per day" />
    <span class="hint">1 to 1000, whatever starts them, except chat turns; new agents start at 20.</span></label>
  <label class="field"><span>Chat turns per day</span>
    <input class="input narrow" type="number" min="1" max="1000" step="1" bind:value={form.maxChats} required aria-label="Chat turns per day" />
    <span class="hint">1 to 1000: the messages it answers in Chat a day, each one run; new agents start at 100.</span></label>
  <label class="field"><span>Cost per run, US$</span>
    <input class="input narrow" type="number" min="0" max="1000" step="0.01" bind:value={form.maxCost} aria-label="Cost per run" />
    <span class="hint" class:warn-text={onChatGPT(form.runtime) && !!form.maxCost}>{costLimitNote(form.runtime, form.maxCost)}</span></label>
  <div class="field"><span>Transcripts</span>
    <label class="check"><input type="checkbox" bind:checked={form.keep} /> Keep transcripts of its runs</label>
    <span class="hint" class:warn-text={form.keep}>{form.keep ? 'Each run’s transcript holds whatever it read and wrote, your mail included. Kept 30 days, on its Runs tab.' : 'Off: loam keeps what each run did (its tools, its messages), not what it read or said.'}</span></div>
  <div class="field"><span>Memory</span>
    <label class="check"><input type="checkbox" bind:checked={form.memories} /> Keeps memories of its runs and of what you tell it</label>
    {#if !form.memories}<span class="hint">It keeps nothing new. It still asks memory what it kept before.</span>{/if}</div>
  <details class="how">
    <summary>How this works</summary>
    <p>{who} runs when you press Run now and when its inbox has something new: a mention, a reply, or a task assigned to it, at the task’s time. For a job that repeats, assign it a recurring task. Each of those runs counts towards the runs per day; chat turns count towards their own cap. Once a cap is reached, it runs again after midnight ({board.tz}).</p>
    <p>The cost per run is at API prices, what the run log shows as API-equivalent: on a subscription you aren’t charged it, but it measures how much of your plan’s usage a run takes. Claude Code checks it after each model response and stops the run there, as failed, “Stopped at its cost limit”. OpenCode and Codex have no such limit.</p>
  </details>
</fieldset>

<style>
  .summary { margin-bottom: var(--s6); padding: var(--s3) var(--s4); border: 1px solid var(--line-strong); border-radius: var(--radius); background: var(--surface); }
  .summary h2 { margin: 0 0 var(--s2); font-size: var(--fs-sm); font-weight: 600; }
  .summary ul { margin: 0; padding: 0; list-style: none; display: grid; gap: var(--s1); font-size: var(--fs-md); color: var(--ink-2); }
  .summary li { padding-left: var(--s4); position: relative; }
  .summary li::before { content: ''; position: absolute; left: 2px; top: 0.6em; width: 5px; height: 5px; border-radius: 50%; background: var(--ink-3); }
  .group { display: grid; gap: var(--s3); min-width: 0; margin: 0 0 var(--s6); padding: 0; border: 0; }
  legend { padding: 0; margin-bottom: var(--s3); font-size: var(--fs-lg); font-weight: 600; color: var(--ink); }
  .hint { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); }
  .hint a { color: var(--accent); }
  .hint strong { font-weight: 600; color: var(--ink-2); }
  .scopes { display: flex; gap: var(--s2) var(--s4); flex-wrap: wrap; align-items: center; }
  label { color: var(--ink-2); }
  .scopes label, .tools label { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; cursor: pointer; }
  input[type='checkbox'] { accent-color: var(--accent); margin: 0; }
  .scopes select { height: 32px; width: auto; }
  .off { opacity: 0.5; cursor: default; }
  .grants { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .grants li { padding: var(--s2) 0; border-bottom: 1px solid var(--line); }
  .who { display: grid; min-width: 0; }
  .vault { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .name { color: var(--ink); font-weight: 600; overflow-wrap: anywhere; }
  .kind { font-size: var(--fs-xs); color: var(--ink-3); }
  .field { display: grid; gap: 6px; }
  .field > span:first-child { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .rate { margin-top: var(--s1); }
  .input.narrow { width: 120px; }
  .input.wide { width: auto; max-width: 100%; }
  .vault { flex-wrap: wrap; }
  .repos { display: grid; gap: var(--s1); margin: var(--s2) 0 0; padding: 0; border: 0; min-width: 0; }
  .repos label { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; min-height: 32px; cursor: pointer; }
  .repos .mono { min-width: 0; }
  .tools { display: grid; grid-template-columns: repeat(2, minmax(0, max-content)); gap: 0 var(--s7); }
  .skills { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .skills li { padding: var(--s2) 0; border-bottom: 1px solid var(--line); }
  .skills label { display: flex; align-items: flex-start; gap: var(--s2); cursor: pointer; }
  .skills input { margin-top: 4px; }
  .plain { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); font-size: var(--fs-sm); }
  .plain li { display: flex; align-items: center; gap: var(--s2); min-height: 40px; border-bottom: 1px solid var(--line); }
  .plain .btn { margin-left: auto; }
  .small { height: 28px; font-size: var(--fs-xs); }
  .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .add { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .add .input:not(.narrow) { flex: 1; min-width: 0; max-width: 280px; }
  .how > p + p { margin-top: var(--s2); }
  .how a { color: var(--accent); }
  .net { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .warn-text { color: var(--warn); }
  .check { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; cursor: pointer; }
  .needs { margin: var(--s2) 0 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .needs .over { color: var(--danger); }
</style>
