<script lang="ts">
  // One integration: the add flow (kind → name → permission → tags → secret refs →
  // Test → Discover → sources → Enable) and, once it exists, the same settings plus the sync log, Sync now,
  // enable/disable and delete with confirmation. The page never sees a secret value, only its name. A kind loam
  // doesn't pull (its declared `ways_in`: Kindle's, pushed) has no interval, Test, sources or Sync now; one that
  // signs in with a push token has the push tokens' panel. Both go by the declaration, never by the kind's name; so do
  // what a declared kind is (`about`), its default interval, and the sign-in panel of a login its script signs in
  // (`signin_script`: when it was signed in, and the script to run), and a kind whose items go into the library
  // (`shelved`) shows no item count. A `Config` field with a `choices` hint (ADR 0034 §1: Snipd's passage: a
  // hook's action) is a group of its labelled values in Settings, on Add and on its page, by the schema. The sync log shows 20 at a time with Show older
  // (lib/logpage), loaded again with the integration, so a poll while it syncs keeps the pages shown.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { LEVEL_NAMES, SOURCE_LEVELS, type SourceLevel } from '../lib/agents';
  import { events } from '../lib/events.svelte';
  import { board } from '../lib/board.svelte';
  import { ago, nextRun, stamp } from '../lib/format';
  import { dreamSaid, dreamsSaid, HEALTH_LABELS, hooked, integrations, KEPT_LABEL, keptInLoam, KIND_LABELS, nextDreamSaid, pulled, shelved, type Dreams, type Integration, type KindInfo,
    type LogRow, type SecretCheck, type Source } from '../lib/integrations.svelte';
  import { LogPage } from '../lib/logpage.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { cleanTag } from '../lib/tags';
  import { FreshCode } from '../lib/freshcode.svelte';
  import type { Allowance } from '../lib/gateway.svelte';
  import { toast } from '../lib/toasts.svelte';
  import { healthChip } from '../lib/status';
  import StatusChip from './StatusChip.svelte';
  import CodeField from './CodeField.svelte';
  import Icon from './Icon.svelte';
  import PushTokens from './PushTokens.svelte';
  import HookAgent from './HookAgent.svelte';
  import { HOOK_DEFAULTS, hookOf, type HookSettings } from '../lib/hookcalls.svelte';
  import { revealGoal } from '../lib/reveal';
  import type { Goal } from '../lib/store.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import ShowOlder from './ShowOlder.svelte';

  // `preset`: a new one's kind picked already (Highlights' Connect Kindle, Connect Snipd), when it's one there is.
  let { id, preset }: { id: number | 'new'; preset?: string } = $props();
  let kinds = $state<KindInfo[]>([]);
  let item = $state<Integration | null>(null);
  let busy = $state('');
  let check = $state<SecretCheck | null>(null);
  let confirming = $state(false);
  let typed = $state(''); // the notes base's name, typed to delete it: it's the only copy of its notes
  let expanded = $state<number | null>(null);
  const log = new LogPage<LogRow>(async (query) => (await api.get<{ log: LogRow[] }>(`/integrations/${item!.id}/log?${query}`)).log);
  let logFailed = $state(false); // its last load failed: said where its rows would be, while there are none
  const loadLog = () => log.load().then(() => (logFailed = false), (err) => { logFailed = true; fail(err); });
  let poll: ReturnType<typeof setInterval> | undefined;

  // The form (drafts, saved on Create or on Save).
  let kind = $state('ics');
  let name = $state('');
  let permission = $state<'read' | 'read_write'>('read');
  let tags = $state('');
  let refs = $state<Record<string, string>>({});
  let interval = $state(15);
  let server = $state(''); // CalDAV: the server, e.g. https://caldav.icloud.com (not a secret)
  let honchoUrl = $state(''); // Honcho: where it is (not a secret)
  let sendWords = $state(true); // Honcho: your words go to its deriver
  let guidance = $state(''); // and what it concludes from them
  let dreamAt = $state(''); // Honcho: when the nightly dream is asked for, HH:MM; '' never
  let dreams = $state<Dreams | null>(null); // and its latest outcomes, as saved: null while memory or its dream is off
  // A vault: the repository, its branch, the paths no agent is served and those a write may only add to, one per line.
  let local = $state(false); // or no repository: a base kept in loam (ADR 0072), chosen as a kind of its own on Add
  let repo = $state('');
  let branch = $state('');
  let hidden = $state('');
  let appendOnly = $state('');
  let linted = $state(''); // where agents' notes are linted on every write
  let indexed = $state(''); // the vault's index notes, which its weekly lint asks to list its notes
  let generated = $state(''); // those loam generates from the notes' frontmatter, with their section and row
  let section = $state('{type}');
  let row = $state('- {link}: {summary}');
  let summarized = $state(''); // where a note the vault lints is asked for a summary:
  let level = $state<SourceLevel>('restricted'); // a vault's (ADR 0066): a new one's, until it's saved otherwise
  let ownerEmails = $state('');
  let obsidianName = $state(''); // the vault's name in Obsidian, by which links from another vault reach it
  let rules = $state(''); // Granola: the tag rules of its meeting notes, one a line, as the server reads them
  let chosen = $state<Record<string, string>>({}); // each of its choices: the value picked
  let picked = $state<Record<string, string[]>>({}); // each of its lists of choices (what loam reads of GitHub): those ticked
  let handTo = $state<HookSettings>({ ...HOOK_DEFAULTS }); // a hook's Hand to an agent: its agent, instruction, level, caps
  // Who can reach a vault: the agents with a grant on it, from their definitions.
  let reach = $state<{ name: string; level: string }[]>([]);
  let allowances = $state<Allowance[]>([]); // a GitHub account's Allow always, each repository's: removed with no code
  const gate = new FreshCode(); // the 6-digit code, once a Create or Save turned out to need one (ADR 0061)
  // A calendar's or a repository's level (ADR 0066): every change of it turns out to need the code (the server says so).
  const levelCode = new FreshCode();
  let levelOf = $state<{ source: Source; level: SourceLevel } | null>(null); // the source and level the code is asked for

  const kindInfo = $derived(kinds.find((k) => k.kind === kind));
  const canWrite = $derived(!!kindInfo?.capabilities.includes('write'));
  const pulls = $derived(pulled(item ?? kindInfo));
  const pushed = $derived((item?.signin ?? kindInfo?.signin) === 'push_token');
  const hook = $derived(hooked(item ?? kindInfo)); // a hook: what it brings goes into your Inbox, or your Reader or your goals
  const handing = $derived(hook && chosen.action === 'agent'); // or to an agent, asking you first
  const script = $derived((item?.signin ?? kindInfo?.signin) === 'held_login' ? kindInfo?.signin_script : null); // its sign-in's script
  // A calendar has calendars, events, tags, time-blocks and "only me"; a vault or a library has none of them.
  const calendar = $derived((kindInfo?.item_type ?? 'event') === 'event');
  const isVault = $derived(kind === 'vault');
  const isGitHub = $derived(kind === 'github'); // its tag, and who can read each repository (ADR 0063)
  // Granola syncs at a time of day (config sync_at), not every N minutes: its own, or the kind's default.
  const syncAt = $derived(String(item?.config.sync_at ?? (kindInfo?.config_schema.properties as Record<string, { default?: unknown }> | undefined)?.sync_at?.default ?? ''));
  const sourcesNoun = $derived(calendar ? 'calendar' : 'source');
  const isNew = $derived(id === 'new');
  const rulesOf = (i: Integration) => ((i.config.tag_rules as string[] | undefined) ?? []).join('\n');
  // Honcho's words settings: its own, or the kind's defaults for one saved before them.
  const honchoDefault = (field: string) => (kinds.find((k) => k.kind === 'honcho')?.config_schema.properties as Record<string, { default?: unknown }> | undefined)?.[field]?.default;
  const sendWordsOf = (i: Integration) => (i.config.send_words ?? honchoDefault('send_words') ?? true) as boolean;
  const guidanceOf = (i: Integration) => (i.config.guidance ?? honchoDefault('guidance') ?? '') as string;
  // null is off, saved so; missing (saved earlier) is the kind's default
  const dreamAtOf = (i: Integration) => ((i.config.dream_at === undefined ? honchoDefault('dream_at') : i.config.dream_at) ?? '') as string;
  // Its config's choices (ADR 0034 §1): each field with a `choices` hint, its values in their order (`enum`), each labelled.
  type Choice = { title?: string; description?: string; default?: string; enum: string[]; choices: Record<string, string> };
  // And its text fields (GitHub's login): each with the `input: text` hint, its first example the placeholder.
  type Text = { title?: string; description?: string; default?: string; examples?: string[]; input?: string };
  const textsOf = (k: string) => Object.entries((kinds.find((x) => x.kind === k)?.config_schema.properties ?? {}) as Record<string, Text>)
    .filter(([, p]) => p.input === 'text');
  const choicesOf = (k: string) => Object.entries((kinds.find((x) => x.kind === k)?.config_schema.properties ?? {}) as Record<string, Choice>)
    .filter(([, p]) => p.choices && p.enum);
  // And its lists of choices (ADR 0034 §1; no kind has one since GitHub's reads went, ADR 0063): an array whose items are the `enum`, a checkbox each, kept in that order.
  type Many = { title?: string; description?: string; default?: string[]; type?: string; items?: { enum?: string[] }; choices?: Record<string, string> };
  const manyOf = (k: string) => Object.entries((kinds.find((x) => x.kind === k)?.config_schema.properties ?? {}) as Record<string, Many>)
    .filter(([, p]) => p.type === 'array' && p.choices && p.items?.enum);
  const inOrder = (k: string, lists: Record<string, string[]>) => Object.fromEntries(manyOf(k).map(([f, p]) =>
    [f, (p.items?.enum ?? []).filter((v) => (lists[f] ?? []).includes(v))]));
  const pickedOf = (i: Integration) => inOrder(i.kind, Object.fromEntries(manyOf(i.kind).map(([f, p]) => [f, (i.config[f] as string[] | undefined) ?? p.default ?? []])));
  const chosenOf = (i: Integration) => Object.fromEntries([...choicesOf(i.kind), ...textsOf(i.kind)].map(([f, p]) => [f, String(i.config[f] ?? p.default ?? '')]));
  const refsOf = (i: Integration) => keptInLoam(i) ? {} : Object.fromEntries((kinds.find((k) => k.kind === i.kind)?.secret_fields ?? Object.keys(i.secret_refs)).map((f) => [f, i.secret_refs[f] ?? '']));
  const dirty = $derived(!!item && (name !== item.name || permission !== item.permission || tags !== item.default_tags.map((t) => `#${t}`).join(' ')
    || interval !== Math.round(item.interval_s / 60) || JSON.stringify(refsOf(item)) !== JSON.stringify(refs) || server !== (item.config.url ?? '')
    || honchoUrl !== (item.config.base_url ?? '') || (item.kind === 'honcho' && (sendWords !== sendWordsOf(item) || guidance !== guidanceOf(item) || dreamAt !== dreamAtOf(item))) || (item.kind === 'vault' && JSON.stringify(vaultConfig()) !== JSON.stringify(vaultOf(item)))
    || (item.kind === 'granola' && rules !== rulesOf(item)) || JSON.stringify(chosen) !== JSON.stringify(chosenOf(item))
    || (handing && JSON.stringify(handTo) !== JSON.stringify(hookOf(item.config)))
    || JSON.stringify(inOrder(item.kind, picked)) !== JSON.stringify(pickedOf(item))));
  const step = $derived.by(() => {
    if (!item) return 0;
    if (item.enabled) return 4; // set up: it syncs, whatever this page has or hasn't tested since
    if (!check?.ok) return 1;
    if (!item.sources?.length) return 2;
    if (!item.enabled) return 3;
    return 4;
  });
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  /** A hook's task, from its log: opened where it is on your board. */
  const openGoal = (id: string) => api.get<Goal>(`/goals/${encodeURIComponent(id)}`).then(revealGoal).catch((err) =>
    err instanceof HttpError && err.status === 404 ? toast('That task is gone', { tone: 'error' }) : fail(err));
  const parseTags = () => tags.split(/[\s,]+/).filter(Boolean).map(cleanTag).filter((t): t is string => !!t);
  function lines(text: string) { return text.split('\n').map((l) => l.trim()).filter(Boolean); }
  function vaultConfig() {
    return { local, url: repo.trim(), branch: branch.trim(), hidden_paths: lines(hidden), append_only_paths: lines(appendOnly), level,
      owner_emails: lines(ownerEmails), obsidian_vault: obsidianName.trim(), lint_paths: lines(linted),
      index_paths: lines(indexed), generated_index_paths: lines(generated), index_section: section.trim(), index_row: row.trim(),
      summary_paths: lines(summarized) };
  }
  function vaultOf(i: Integration) {
    return { local: keptInLoam(i), url: (i.config.url as string) ?? '', branch: (i.config.branch as string) ?? '', hidden_paths: (i.config.hidden_paths as string[]) ?? [],
      append_only_paths: (i.config.append_only_paths as string[]) ?? [], level: (i.config.level as SourceLevel) ?? 'restricted',
      owner_emails: (i.config.owner_emails as string[]) ?? [], obsidian_vault: (i.config.obsidian_vault as string) ?? '', lint_paths: (i.config.lint_paths as string[]) ?? [],
      index_paths: (i.config.index_paths as string[]) ?? [], generated_index_paths: (i.config.generated_index_paths as string[]) ?? [],
      index_section: (i.config.index_section as string) ?? '{type}', index_row: (i.config.index_row as string) ?? '- {link}: {summary}',
      summary_paths: (i.config.summary_paths as string[]) ?? [] };
  }

  // Memory's last dreams come with the integration, adopted together, so the form is drawn once, whole: arriving a
  // round trip later, 14 of them pushed Save 345 px down under a phone user's finger. None asked for another kind. A failed
  // fetch keeps what's shown, unsaid: it's a readout, and the page polls load() while a sync runs.
  // staff-engineer: refetched on load, Save and Enable only, so after a Save or Enable that makes tonight's due now the
  // page says "Next: now" until it's opened again, though the scheduler asks within a minute. The way up, if that ever
  // confuses: refetch once a tick (30 s) has passed while it says now.
  const dreamsOf = (k: string) => (k === 'honcho' ? api.get<Dreams | null>('/memories/dreams').catch(() => dreams) : Promise.resolve(null));

  function adopt(i: Integration, d: Dreams | null) {
    item = i;
    dreams = i.enabled && dreamAtOf(i) ? d : null; // off: nothing to say, whatever a failed fetch kept
    void loadLog();
    name = i.name;
    permission = i.permission;
    tags = i.default_tags.map((t) => `#${t}`).join(' ');
    interval = Math.round(i.interval_s / 60);
    refs = refsOf(i);
    kind = i.kind;
    server = (i.config.url as string | undefined) ?? '';
    honchoUrl = (i.config.base_url as string | undefined) ?? '';
    [sendWords, guidance, dreamAt] = [sendWordsOf(i), guidanceOf(i), dreamAtOf(i)];
    rules = rulesOf(i);
    chosen = chosenOf(i);
    picked = pickedOf(i);
    handTo = hookOf(i.config);
    if (i.kind === 'vault') {
      const v = vaultOf(i);
      local = v.local;
      [repo, branch, hidden, appendOnly, level, ownerEmails, obsidianName, linted, indexed] = [v.url, v.branch, v.hidden_paths.join('\n'), v.append_only_paths.join('\n'),
        v.level, v.owner_emails.join('\n'), v.obsidian_vault, v.lint_paths.join('\n'), v.index_paths.join('\n')];
      [generated, section, row, summarized] = [v.generated_index_paths.join('\n'), v.index_section, v.index_row, v.summary_paths.join('\n')];
      void api.get<{ agents: { name: string; vault_grants?: { vault_id: number; level: string }[] }[] }>('/agents').then((r) => {
        // what each may do: its grant, capped by what loam may do with the vault (loam/agents.py vault_level)
        reach = r.agents.flatMap((a) => (a.vault_grants ?? []).filter((g) => g.vault_id === i.id)
          .map((g) => ({ name: a.name, level: i.permission === 'read_write' ? g.level : 'read' })));
      }).catch(fail);
    }
    if (i.kind === 'github') void loadAllowances(i.id);
  }

  async function loadAllowances(account: number) {
    try {
      allowances = (await api.get<{ allowances: Allowance[] }>('/github/allowances')).allowances.filter((a) => a.account_id === account);
    } catch (err) {
      fail(err);
    }
  }

  async function removeAllowance(a: Allowance) {
    try {
      await api.del(`/github/allowances/${a.id}`);
      toast(`${a.agent}’s writes to ${a.words} on ${a.repo} wait for you again`);
    } catch (err) {
      fail(err);
    } finally {
      if (item) await loadAllowances(item.id);
    }
  }

  async function load() {
    if (isNew) return;
    try {
      const [i, d] = await Promise.all([integrations.get(id as number), dreamsOf(item?.kind ?? 'honcho')]); // its kind unknown yet: asked
      adopt(i, i.kind === 'honcho' ? d : null);
    } catch (err) {
      fail(err);
      location.hash = '#/settings/sources';
    }
  }

  onMount(() => {
    void integrations.loadKinds().then((k) => {
      kinds = k;
      if (isNew && preset && k.some((x) => x.kind === preset)) kind = preset;
      if (isNew) refs = Object.fromEntries((k.find((x) => x.kind === kind)?.secret_fields ?? []).map((f) => [f, '']));
      void load();
    }).catch(fail);
    poll = setInterval(() => { if (item?.syncing || (item?.enabled && !item.last_run_at && pulled(item))) void load(); }, 1500);
    return () => clearInterval(poll);
  });
  $effect(() => {
    if (isNew && kindInfo) refs = Object.fromEntries(kindInfo.secret_fields.map((f) => [f, refs[f] ?? '']));
  });
  /** Add's kinds: each as it is, and notes kept in loam, a vault without a repository (`local`), asked only its name. */
  function pick(value: string) {
    local = value === 'local';
    kind = local ? 'vault' : value;
    if (local) [repo, branch, tags] = ['', '', ''];
    if (local ? !name.trim() : name === 'Notes') name = local ? 'Notes' : '';
  }
  $effect(() => { // a new one's text fields and choices, as its kind has them (empty, or their defaults), each time the kind changes
    if (isNew && kindInfo) chosen = Object.fromEntries([...textsOf(kindInfo.kind), ...choicesOf(kindInfo.kind)].map(([f, p]) => [f, String(p.default ?? '')]));
  });
  $effect(() => { // a vault: loam writes notes to it, so read & write, and a short interval
    if (isNew && kindInfo?.interval_s) interval = Math.round(kindInfo.interval_s / 60); // its declared default
    if (isNew && !canWrite) permission = 'read'; // a kind that only reads: Read and write isn't offered, so not kept
    if (isNew && kind === 'vault') [permission, interval] = ['read_write', 5];
    if (isNew && kind === 'granola') [permission, interval] = ['read', 60]; // nightly (sync_at); the interval is its backoff's base
  });

  function body(fresh?: Record<string, unknown>) {
    return { name: name.trim(), permission, default_tags: parseTags(), secret_refs: local ? {} : refs, interval_s: Math.max(1, interval) * 60,
      // staff-engineer: a choice changed goes with the config as it is; no kind has both choices and a hand-written config below.
      // The config is the page's, so a kind whose config a script also sets refetches first, as Granola's save does.
      ...(item && (JSON.stringify(chosen) !== JSON.stringify(chosenOf(item)) || JSON.stringify(inOrder(item.kind, picked)) !== JSON.stringify(pickedOf(item)))
        ? { config: { ...item.config, ...chosen, ...inOrder(item.kind, picked) } } : {}),
      ...(!item && Object.keys(chosen).length ? { config: { ...chosen } } : {}), // a new one: its text fields and choices
      // the rest of its config as it is: one Settings → Setup connected keeps its username there (ADR 0062)
      ...(kind === 'caldav' ? { config: { ...(item?.config ?? {}), url: server.trim() } } : {}),
      // all of it: the server fills in what's missing with the defaults, your guidance too
      ...(kind === 'honcho' ? { config: { base_url: honchoUrl.trim(), ...(item ? { send_words: sendWords, guidance, dream_at: dreamAt || null } : {}) } } : {}),
      ...(kind === 'vault' ? { config: vaultConfig() } : {}),
      // every line as typed: the server leaves out blank ones, and names a bad one by its number here
      ...(kind === 'granola' && item && rules !== rulesOf(item) ? { config: { ...(fresh ?? item.config), tag_rules: rules.split('\n') } } : {}),
      // a hook handing calls to an agent: all of it, the server asks for the code when the agent, instruction or level changed
      ...(handing ? { config: { ...(item?.config ?? {}), ...chosen, ...handTo, instruction: handTo.instruction.trim() } } : {}) };
  }

  async function create(e: SubmitEvent) {
    e.preventDefault();
    if (busy) return;
    busy = 'create';
    try {
      const made = await integrations.create(gate.with({ config: {}, kind, ...body() }));
      gate.done();
      await integrations.load();
      location.hash = `#/settings/sources/${made.id}`;
    } catch (err) {
      if (!gate.caught(err)) fail(err);
    } finally {
      busy = '';
    }
  }

  async function save() {
    if (!item || busy) return;
    busy = 'save';
    try {
      // Granola's rules go with the rest of its config as it is now: scripts/vault-add.sh may have set its vault meanwhile
      const fresh = item.kind === 'granola' && rules !== rulesOf(item) ? (await integrations.get(item.id)).config : undefined;
      const saved = await integrations.patch(item.id, gate.with(body(fresh)));
      gate.done();
      adopt(saved, await dreamsOf(saved.kind)); // after the save: its dream time may have changed
      check = null;
      toast('Saved');
      await integrations.load();
    } catch (err) {
      if (!gate.caught(err)) fail(err);
    } finally {
      busy = '';
    }
  }

  async function test() {
    if (!item) return;
    busy = 'test';
    try {
      check = await integrations.test(item.id);
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  async function discover() {
    if (!item) return;
    busy = 'discover';
    try {
      const { sources } = await integrations.discover(item.id);
      toast(`${sources.length} ${sourcesNoun}${sources.length === 1 ? '' : 's'} found`);
      await load();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  async function patchSource(s: Source, change: Record<string, unknown>) {
    if (!item) return;
    try {
      await integrations.patchSource(item.id, s.id, change);
      if (levelOf?.source.id === s.id) closeLevel(); // made: the code field goes
      await load();
      void events.refresh();
    } catch (err) {
      if (typeof change.level === 'string' && levelCode.caught(err)) levelOf = { source: s, level: change.level as SourceLevel };
      else {
        if (levelOf?.source.id === s.id) closeLevel(); // refused for another reason: neither the level nor the code stays shown
        fail(err);
      }
    }
  }
  const setLevel = () => void (levelOf && patchSource(levelOf.source, levelCode.with({ level: levelOf.level })));
  function closeLevel() {
    levelOf = null;
    levelCode.done();
  }
  // What a source's level picker shows: the one asked for while its code is, else its own.
  const shownLevel = (s: Source) => (levelOf?.source.id === s.id ? levelOf.level : s.level ?? 'restricted');

  async function setEnabled(enabled: boolean) {
    if (!item) return;
    busy = 'enable';
    try {
      const changed = await integrations.patch(item.id, { enabled });
      adopt(changed, await dreamsOf(changed.kind));
      toast(enabled ? (pulls ? 'Enabled · syncing now' : 'Enabled') : 'Disabled');
      await integrations.load();
      void events.refresh();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  async function syncNow() {
    if (!item) return;
    try {
      await integrations.sync(item.id);
      item = { ...item, syncing: true };
      toast('Sync started');
    } catch (err) {
      fail(err);
    }
  }

  /** Notes kept in loam whose folder isn't as loam saved it (ADR 0072): every file in it kept as it is, as a new version. */
  async function keep() {
    if (!item) return;
    busy = 'keep';
    try {
      await api.post(`/integrations/${item.id}/keep`);
      toast('Kept as they are; syncing them now');
      await load();
      await integrations.load();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  async function acknowledge() {
    if (!item) return;
    await integrations.acknowledge(item.id).catch(fail);
    await load();
    await integrations.load();
  }

  async function remove() {
    if (!item) return;
    try {
      await integrations.remove(item.id, keptInLoam(item) ? typed.trim() : undefined);
      toast(`Deleted ${item.name}`);
      await integrations.load();
      void events.refresh();
      location.hash = '#/settings/sources';
    } catch (err) {
      fail(err);
    }
  }

  const counts = (r: LogRow) => r.counts ? ['added', 'updated', 'deleted', 'unchanged'].filter((k) => r.counts![k]).map((k) => `${r.counts![k]} ${k}`).join(', ') || '0 changes' : '';
  const when = (iso: string) => stamp(iso, board.tz, board.now);
  const pinnedNames = $derived(tagStore.pinned.map((t) => `#${t.display}`).join(' '));
</script>

<div class="page">
  {#if isNew}
    <SettingsHead title="Add an integration" parent={{ href: '#/settings/sources', label: 'Sources' }} lead="A calendar, or a vault of notes, that loam reads, or reads and writes; nothing syncs until you test it, discover it and enable it." />
    <form class="form" onsubmit={create}>
      <label class="field"><span>Kind</span>
        <select class="input" value={local ? 'local' : kind} onchange={(e) => pick(e.currentTarget.value)} aria-label="Kind">
          {#each kinds as k (k.kind)}{#if k.kind === 'vault'}<option value="local">{KEPT_LABEL}</option>{/if}<option value={k.kind}>{KIND_LABELS[k.kind] ?? k.kind}</option>{/each}
        </select>
      </label>
      {#if kind === 'ics'}<p class="hint muted">A published calendar link (Outlook, Google, iCloud). Read-only by nature.</p>{/if}
      {#if kind === 'caldav'}
        <p class="hint muted">A calendar account loam can read and write, signed in with an app-specific password. Google and Outlook don’t offer this: add them as ICS subscriptions.</p>
        <label class="field"><span>Server</span><input class="input mono" bind:value={server} placeholder="https://caldav.icloud.com" required aria-label="Server" autocomplete="off" spellcheck="false" />
          <span class="hint muted">iCloud: https://caldav.icloud.com · Fastmail: https://caldav.fastmail.com/dav/ · Nextcloud: your server’s address.</span></label>
      {/if}
      {#if kind === 'honcho'}
        <p class="hint muted">Your Honcho instance, where every agent keeps its own memories through loam: agents call remember and recall on loam, never Honcho. <code>scripts/honcho-token.sh</code> makes a key for the workspace loam only and stores it as HONCHO_API_KEY.</p>
        <label class="field"><span>Server</span><input class="input mono" bind:value={honchoUrl} placeholder="http://honcho-api:8000" required aria-label="Honcho server" autocomplete="off" spellcheck="false" />
          <span class="hint muted">https, or http inside this machine or its network (http://honcho-api:8000).</span></label>
      {/if}
      {#if local}
        <p class="hint muted">Markdown notes that live in loam, with links between them, images, search and history. There’s nothing to connect. They start Restricted: an agent reads them only once you let it.</p>
      {:else if kind === 'vault'}
        <p class="hint muted">A git repository of Markdown notes, like an Obsidian vault on GitHub. loam keeps a clone, pulls what you push from Obsidian and pushes what changes in loam as commits by “loam (…)”. Agents only reach it through loam, once you grant it. <code>scripts/vault-token.sh</code> stores its token (a fine-grained token for this one repository, Contents read and write); <code>scripts/vault-add.sh</code> adds Personal or your work notes in one go.</p>
        {@render vaultFields()}
      {/if}
      {#if kind === 'granola'}
        <p class="hint muted">Your Granola meeting notes, each kept in loam for good, synced every evening at {syncAt}. loam signs in to Granola itself: <code>scripts/granola-login.sh</code> adds this source and signs in, in one go.</p>
      {/if}
      {#if pushed && !hook}
        <p class="hint muted">loam doesn’t sync it: what it has is pushed to loam by a browser extension, with a push token you make once it’s created and enabled.</p>
      {/if}
      {#if kindInfo?.about}<p class="hint muted">{kindInfo.about}{#if script} <code>{script}</code> adds this source and signs in, in one go.{/if}</p>{/if}
      {#each textsOf(kind) as [f, p] (f)}{@render textField(f, p)}{/each}
      {#each choicesOf(kind) as [f, p] (f)}{@render choiceField(f, p)}{/each}
      {#if handing}<HookAgent bind:value={handTo} />{/if}
      <label class="field"><span>Name</span><input class="input" bind:value={name} placeholder={kind === 'honcho' ? 'Memory' : kind === 'vault' ? 'Personal' : isGitHub ? 'Personal on GitHub' : hook ? 'Home Assistant' : 'Work (Outlook)'} maxlength="60" required aria-label="Name" /></label>
      {#if !local}<fieldset class="field"><legend>Permission</legend>
        <label class="radio"><input type="radio" bind:group={permission} value="read" /> Read</label>
        {#if canWrite}<label class="radio"><input type="radio" bind:group={permission} value="read_write" /> Read and write</label>{/if}
      </fieldset>{/if}
      {#if calendar}<label class="field"><span>Default tags</span><input class="input" bind:value={tags} placeholder={pinnedNames || '#work'} aria-label="Default tags" /><span class="hint muted">Applied to everything it brings in, so the filter covers events too.</span></label>{/if}
      {#if isVault && !local}<label class="field"><span>Tag</span><input class="input" bind:value={tags} placeholder="#personal" required aria-label="Tag" /><span class="hint muted">The planner’s tag that is this vault’s scope: #personal for Personal, #work for your work notes.</span></label>{/if}
      {#if isGitHub}<label class="field"><span>Tag</span><input class="input" bind:value={tags} placeholder="#personal" required aria-label="Tag" /><span class="hint muted">The planner’s tag for this account: #personal for your own, #work for a work account.</span></label>{/if}
      {#each local ? [] : kindInfo?.secret_fields ?? [] as f (f)}
        <label class="field"><span>Secret reference for {f}</span>
          <input class="input mono" bind:value={refs[f]} placeholder={kind === 'honcho' ? 'HONCHO_API_KEY' : kind === 'vault' ? 'VAULT_PERSONAL_TOKEN' : isGitHub ? 'GITHUB_OCTO_OWNER_TOKEN' : 'OUTLOOK_ICS_URL'} aria-label="Secret reference for {f}" required autocomplete="off" spellcheck="false" />
          <span class="hint muted">The secret's name in Infisical or .env. Never the value.</span>
        </label>
      {/each}
      {#if kind === 'granola'}{@render nightly()}{:else if pulls && !local}
        <label class="field"><span>Sync every</span><span class="row"><input class="input num" type="number" min="1" max="1440" bind:value={interval} aria-label="Sync interval in minutes" /> minutes</span></label>
      {/if}
      {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} />{/if}
      <div class="actions"><button class="btn primary" disabled={!!busy || !name.trim()}>Create</button><a class="btn quiet" href="#/settings/sources">Cancel</a></div>
    </form>
  {:else if !item}
    <p class="muted">Loading…</p>
  {:else}
    <SettingsHead title={item.name} parent={{ href: '#/settings/sources', label: 'Sources' }}>
      {#snippet meta()}
        <span class="status">
          <StatusChip {...healthChip({ health: item!.health, synced: !!item!.last_success_at, syncing: item!.syncing })} />
          {[item!.syncing ? 'Syncing…' : HEALTH_LABELS[item!.health], item!.last_success_at && `last synced ${ago(item!.last_success_at)}`,
            item!.enabled && item!.next_run_at && !item!.syncing && nextRun(item!.next_run_at, board.now),
            pulls && !shelved(item) && `${item!.item_count} ${calendar ? 'event' : isVault ? 'note' : 'item'}${item!.item_count === 1 ? '' : 's'}`].filter(Boolean).join(' · ')}
        </span>
      {/snippet}
      {#if item.enabled && pulls}<button class="btn" onclick={syncNow} disabled={item.syncing}><Icon name="sync" size={15} />Sync now</button>{/if}
      <button class="btn" onclick={() => setEnabled(!item!.enabled)} disabled={busy === 'enable'}>{item.enabled ? 'Disable' : 'Enable'}</button>
    </SettingsHead>
    {#if item.last_error}<p class="notice danger" role="alert">{item.last_error}{#if item.attention} <button class="link" onclick={acknowledge}>Acknowledge</button>{/if}</p>{/if}
    {#if item.keep}<div class="notice warn keep" role="region" aria-label="Keep the notes">
      <p>The folder these notes are in isn’t as loam last saved it, so loam stopped rather than lose a note. <strong>Keep the notes as they are now</strong> saves every file in the folder as it is, as a new version: nothing is deleted, and the versions before stay in the history. Or restore a backup instead.</p>
      <button class="btn" onclick={keep} disabled={busy === 'keep'}>Keep the notes as they are now</button>
    </div>{/if}
    {#if item.conflicts && item.kind === 'vault'}<p class="notice warn" role="alert">{item.conflicts === 1 ? 'A conflict needs' : `${item.conflicts} conflicts need`} a look; the log below names the notes. A sync's conflict: a merge left both versions in the note between conflict markers, on GitHub too; resolve it in Obsidian and the next sync sees it. A write's conflict: the note had changed on GitHub, so loam's change wasn't applied. <button class="link" onclick={acknowledge}>Acknowledge</button></p>
    {:else if item.conflicts}<p class="notice warn" role="alert">{item.conflicts} edit{item.conflicts === 1 ? '' : 's'} weren’t applied because the event changed in your calendar first; your values are in the log below. <button class="link" onclick={acknowledge}>Acknowledge</button></p>
    {:else if item.attention && !item.last_error}<p class="notice warn" role="alert">Something needs your attention in the log below. <button class="link" onclick={acknowledge}>Acknowledge</button></p>{/if}

    {#if step < 4 && pulls}
      <ol class="steps" aria-label="Setup steps">
        <li class:done={step > 1} class:now={step === 1}>Test the secret</li>
        <li class:done={step > 2} class:now={step === 2}>Discover {sourcesNoun}s</li>
        <li class:done={step > 3} class:now={step === 3}>Enable</li>
      </ol>
    {/if}

    <section aria-labelledby="settings-h">
      <h2 id="settings-h">Settings</h2>
      <div class="form">
        <label class="field"><span>Name</span><input class="input" bind:value={name} maxlength="60" aria-label="Name" /></label>
        <fieldset class="field"><legend>Permission</legend>
          <label class="radio"><input type="radio" bind:group={permission} value="read" /> Read</label>
          {#if canWrite}<label class="radio"><input type="radio" bind:group={permission} value="read_write" /> Read and write</label>{/if}
        </fieldset>
        {#if calendar}<label class="field"><span>Default tags</span><input class="input" bind:value={tags} placeholder={pinnedNames || '#work'} aria-label="Default tags" /></label>{/if}
        {#if isVault}<label class="field"><span>Tag</span><input class="input" bind:value={tags} aria-label="Tag" /></label>{@render vaultFields()}{/if}
        {#if isGitHub}<label class="field"><span>Tag</span><input class="input" bind:value={tags} aria-label="Tag" /></label>{/if}
        {#each textsOf(item.kind) as [f, p] (f)}{@render textField(f, p)}{/each}
        {#if item.kind === 'granola'}
          <label class="field"><span>Tag rules</span><textarea class="input mono" rows="4" bind:value={rules} placeholder={'domain example.com: #work\ntitle mentoring: #personal #mentoring'} aria-label="Tag rules" spellcheck="false"></textarea>
            <span class="hint muted">One a line: an attendee’s email domain (or one under it) or words in the title, then the tags of its meeting notes. The first that matches, top to bottom; your own address never counts (but for a meeting Granola doesn't say who you are in, a rule for your own domain matches it). A rule with <code>#private</code> makes every meeting it matches #private, whichever rule gives the other tags: hidden from agents below private clearance. Removing such a rule, or narrowing it, takes the 6-digit code. A note whose <code>tags:</code> line you changed keeps yours.</span></label>
          <label class="field"><span>Default tags</span><input class="input" bind:value={tags} placeholder="#meetings" aria-label="Default tags" />
            <span class="hint muted">A meeting no rule matches gets these.</span></label>
        {/if}
        {#if item.kind === 'caldav'}<label class="field"><span>Server</span><input class="input mono" bind:value={server} aria-label="Server" autocomplete="off" spellcheck="false" /></label>{/if}
        {#if item.kind === 'honcho'}
          <label class="field"><span>Server</span><input class="input mono" bind:value={honchoUrl} aria-label="Honcho server" autocomplete="off" spellcheck="false" /></label>
          <div class="field">
            <label><input type="checkbox" bind:checked={sendWords} /> Send my words to memory</label>
            <span class="hint muted">Your messages to agents and your comments that reach them go to Honcho as your words, and its deriver concludes facts about you from them: a call to your Honcho’s LLM for each batch. Agents cleared for your profile recall those facts; User & Memory shows how many each message makes. Off: each agent keeps its own memory of them, as before.</span>
            {#if item.backfill && item.backfill.sent < item.backfill.total}<span class="hint muted">Backfill: {item.backfill.sent.toLocaleString('en')} of {item.backfill.total.toLocaleString('en')} sent</span>{/if}
          </div>
          <label class="field"><span>Deriver guidance</span><textarea class="input" rows="4" maxlength="4000" bind:value={guidance} aria-label="Deriver guidance"></textarea>
            <span class="hint muted">What Honcho’s deriver concludes from your words, and what it leaves out. Empty: Honcho’s own.</span></label>
          <label class="field"><span>Nightly dream</span><input class="input" type="time" bind:value={dreamAt} aria-label="Nightly dream" />
            <span class="hint muted">Each night at this time loam asks Honcho to consolidate what it concluded from your words: merge duplicates, retire what’s outdated, keep its short list of stable facts. A call to your Honcho’s LLM, and none on a night with nothing new. Empty: never (Honcho still dreams on its own, after 50 new facts). Switched on, or moved to a time already past today, it dreams right away, once.</span></label>
          {#if dreams}
            <div class="field" role="group" aria-labelledby="dreams-h">
              <span id="dreams-h">Last dreams</span>
              <span class="hint-line">{dreamsSaid(dreams.dreams)} Next: {nextDreamSaid(dreams)}.</span>
              {#if dreams.dreams.length}
                <ol class="dreams" aria-label="Last dreams, newest first">
                  {#each dreams.dreams as d (d.id)}
                    <li class:refused={d.outcome === 'refused'}><time datetime={d.at}>{stamp(d.at, dreams.timezone, board.now)}</time> <span>{dreamSaid(d)}</span></li>
                  {/each}
                </ol>
              {/if}
            </div>
          {/if}
        {/if}
        {#each choicesOf(item.kind) as [f, p] (f)}{@render choiceField(f, p)}{/each}
        {#if handing}{#key item.modified_at}<HookAgent bind:value={handTo} saved={item} />{/key}{/if}
        {#each manyOf(item.kind) as [f, p] (f)}
          <fieldset class="field"><legend>{p.title ?? f}</legend>
            {#each p.items?.enum ?? [] as value (value)}<label class="radio"><input type="checkbox" bind:group={picked[f]} {value} /> {p.choices?.[value] ?? value}</label>{/each}
            {#if p.description}<span class="hint muted">{p.description}</span>{/if}
          </fieldset>
        {/each}
        {#each Object.keys(refs) as f (f)}
          <label class="field"><span>Secret reference for {f}</span>
            <span class="row">
              <input class="input mono" bind:value={refs[f]} aria-label="Secret reference for {f}" autocomplete="off" spellcheck="false" />
              {#if check?.secrets[f]}
                <span class="check" class:ok={check.secrets[f].found} role="status">{check.secrets[f].found ? '✓ secret found' : `✗ ${check.secrets[f].error ?? 'not found'}`}</span>
              {/if}
            </span>
          </label>
        {/each}
        {#if item.kind === 'granola'}{@render nightly()}{:else if pulls}
          <label class="field"><span>Sync every</span><span class="row"><input class="input num" type="number" min="1" max="1440" bind:value={interval} aria-label="Sync interval in minutes" /> minutes</span></label>
        {/if}
        {#if gate.asked}<CodeField bind:code={gate.code} said={gate.asked} tries={gate.tries} onenter={save} />{/if}
        <div class="actions">
          {#if pulls}<button class="btn" onclick={test} disabled={!!busy || dirty}>{busy === 'test' ? 'Testing…' : 'Test'}</button>{/if}
          <button class="btn primary" onclick={save} disabled={!dirty || !!busy}>Save</button>
          {#if dirty && pulls}<span class="muted hint">Save before testing.</span>{/if}
          {#if check && !dirty && Object.keys(refs).length}<span class="muted hint">via {check.store === 'infisical' ? 'Infisical' : 'the environment'}</span>{/if}
        </div>
        {#if check?.checks?.length && !dirty}
          <ul class="checks" role="status">{#each check.checks as c, i (i)}<li class="check" class:ok={c.ok}>{c.ok ? '✓' : '✗'} {c.message}</li>{/each}</ul>
        {/if}
      </div>
    </section>

    {#if pushed}<PushTokens source={item} />{/if}

    {#if script}<section aria-labelledby="signin-h">
      <h2 id="signin-h">Sign-in</h2>
      <p class="hint-line">{#if item.login}Signed in {ago(item.login.at)}.{:else}Not signed in yet.{/if} loam signs in to {KIND_LABELS[item.kind]?.split(' (')[0] ?? item.kind} itself:
        run <code>{script}</code> on the server (over SSH is fine, in an interactive session) and open the address it prints in a browser
        where you’re signed in to {KIND_LABELS[item.kind]?.split(' (')[0] ?? item.kind}{item.login ? '. Run it again to sign in again; it keeps everything this source brought' : ''}.</p>
    </section>{/if}

    {#if pulls}<section aria-labelledby="calendars-h">
      <div class="head"><h2 id="calendars-h">{calendar ? 'Calendars' : 'Sources'}</h2><button class="btn" onclick={discover} disabled={!!busy}>{busy === 'discover' ? 'Discovering…' : item.sources?.length ? 'Discover again' : 'Discover'}</button></div>
      {#if !item.sources?.length}
        <p class="muted">Nothing discovered yet. Test the secret, then Discover.</p>
      {:else}
        <div class="scroll"><table>
          <thead><tr><th>Show</th><th>{calendar ? 'Calendar' : 'Source'}</th>{#if calendar}<th>Tags</th>{/if}<th>Permission</th>{#if isGitHub}<th>Level</th>{/if}{#if calendar && item.permission === 'read_write'}<th title="Where b puts a goal">Time-blocks</th>{/if}{#if calendar}<th title="Only you write to it: @agent in its events reaches that agent">Only I write</th><th title="What reading it counts as (ADR 0066)">Level</th>{/if}<th>Synced</th></tr></thead>
          <tbody>
            {#each item.sources as s (s.id)}
              <tr>
                <td><input type="checkbox" checked={s.visible} aria-label="Show {s.name}" onchange={(e) => patchSource(s, { visible: e.currentTarget.checked })} /></td>
                <td>{#if calendar}<span class="swatch" style:--c={s.color ?? 'var(--ink-3)'}></span>{/if}{s.name}</td>
                {#if calendar}<td>
                  <input class="input small" value={s.tags_override ? s.tags_override.map((t) => `#${t}`).join(' ') : ''} placeholder={item.default_tags.map((t) => `#${t}`).join(' ') || 'default'}
                    aria-label="Tags for {s.name}" title="Leave empty for the integration's default tags"
                    onchange={(e) => { const v = e.currentTarget.value.trim(); patchSource(s, { tags_override: v ? v.split(/[\s,]+/).map(cleanTag).filter(Boolean) : null }); }} />
                </td>{/if}
                <td>
                  {#if item.permission === 'read_write'}
                    <select class="input small" value={s.permission_override ?? ''} aria-label="Permission for {s.name}" onchange={(e) => patchSource(s, { permission_override: e.currentTarget.value || null })}>
                      <option value="">read & write</option><option value="read">read only</option>
                    </select>
                  {:else}<span class="muted">read</span>{/if}
                </td>
                {#if isGitHub}<td>{@render readers(s)}</td>{/if}
                {#if calendar && item.permission === 'read_write'}
                  <td>
                    {#if s.writable}
                      <input type="radio" name="time-block" checked={s.time_block} aria-label="Time-block into {s.name}" title="Press b on a timed goal to block it here"
                        onchange={() => patchSource(s, { time_block: true })} />
                    {:else}<span class="muted">–</span>{/if}
                  </td>
                {/if}
                {#if calendar}<td><input type="checkbox" checked={s.owner_only} aria-label="Only I write to {s.name}"
                  title="Tick only if nobody else writes events here: then @assistant in its events reaches that agent, like in your goals. Invites and meetings with guests are ignored even here. Leave shared and work calendars unticked."
                  onchange={(e) => patchSource(s, { owner_only: e.currentTarget.checked })} /></td>
                  <td><select class="input small" value={shownLevel(s)} aria-label="Level of {s.name}"
                    onchange={(e) => patchSource(s, { level: e.currentTarget.value })}>
                    {#each SOURCE_LEVELS as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}
                  </select></td>{/if}
                <td class="muted">{s.last_synced_at ? ago(s.last_synced_at) : '–'}</td>
              </tr>
            {/each}
          </tbody>
        </table></div>
        {#if levelOf && levelCode.asked}<div class="field" role="group" aria-label="Level of {levelOf.source.name}">
          <CodeField bind:code={levelCode.code} said={levelCode.asked} tries={levelCode.tries} onenter={setLevel} />
          <div class="actions"><button class="btn primary" onclick={setLevel}>Make {levelOf.source.name} {levelOf.level}</button><button class="btn" onclick={closeLevel}>Cancel</button></div>
        </div>{/if}
        {#if isGitHub}<section class="allowed" aria-labelledby="allowed-h">
          <h3 id="allowed-h">Allowed always</h3>
          {#if allowances.length}
            <ul>
              {#each allowances as a (a.id)}
                <li><span class="mono">{a.repo}</span>: {a.agent} may {a.words} without asking you <code class="mono muted">{a.kind}</code>
                  <span class="muted">since {ago(a.created_at)}</span>
                  <button class="btn quiet small" onclick={() => removeAllowance(a)} aria-label="Remove: {a.agent} may {a.words} on {a.repo}">Remove</button></li>
              {/each}
            </ul>
          {:else}<p class="muted">Nothing: every write an agent asks for here waits for you in your Inbox.</p>{/if}
          <p class="hint muted">You allow a kind of write always from a held one in your Inbox, for that agent on that repository, with your 6-digit code. Removing one needs no code: its next write of that kind waits for you again.</p>
        </section>{/if}
        {#if isGitHub}<p class="hint muted">A repository’s level follows what GitHub says at each sync. A public one is Standard. A private one is Restricted; one your account owns you may make Private, when no one else can read it and no app or workflow copies its issues or comments anywhere else. Changing it either way takes the 6-digit code. One an organization or someone else owns, and a fork (whoever can read the repository it came from can read it), are always Restricted. A run that has read a Restricted or Private one sends messages only to you. One loam hasn’t checked yet counts as Restricted; it’s checked at the first sync after you switch it on.</p>{/if}
        {#if calendar}<p class="hint muted">Level: what reading a calendar counts as. A new one is Restricted; changing it either way takes the 6-digit code. Only I write isn’t a level: it says whether an @mention in its events reaches an agent.</p>{/if}
        {#if isVault}
          {#each item.sources as s (s.id)}
            {#if s.status?.head}
              <dl class="vault">
                <dt>{local ? 'Latest version' : 'Branch'}</dt><dd>{#if !local}{`${s.status.branch} · `}{/if}<span class="mono">{s.status.head.slice(0, 7)}</span> · {item.item_count} note{item.item_count === 1 ? '' : 's'}</dd>
                <dt>Hidden from agents</dt><dd>{vaultOf(item).hidden_paths.join(' · ') || 'nothing besides .obsidian, .git and the agent folders'}</dd>
                <dt>Append-only</dt><dd>{vaultOf(item).append_only_paths.join(' · ') || 'none'}</dd>
                <dt>Lints agents’ notes in</dt><dd>{vaultOf(item).lint_paths.join(' · ') || 'nothing'}</dd>
                <dt>Index notes</dt><dd>{vaultOf(item).index_paths.join(' · ') || 'none: no note is asked to be in an index'}</dd>
                <dt>Generated by loam</dt><dd>{vaultOf(item).generated_index_paths.join(' · ') || 'none: every index is kept by hand'}</dd>
                <dt>Summary asked in</dt><dd>{vaultOf(item).summary_paths.join(' · ') || 'nowhere'}</dd>
                <dt>Name in Obsidian</dt><dd>{vaultOf(item).obsidian_vault || 'none: no links from another vault reach it'}</dd>
                <dt>Agents</dt><dd>{reach.length ? reach.map((r) => `${r.name} (${r.level === 'write' ? 'read and write' : 'read'})`).join(' · ') : 'none: grant one on its Access tab'}</dd>
                <dt>Conflicts</dt><dd>{#if s.status.conflicts?.length}<span class="danger-text">{s.status.conflicts.join(' · ')}</span>{:else}none{/if}</dd>
              </dl>
            {/if}
          {/each}
        {/if}
      {/if}
    </section>{/if}

    <section aria-labelledby="log-h">
      <h2 id="log-h">Sync log</h2>
      {#if !log.rows.length}
        {#if log.loaded}<p class="muted">Nothing yet.</p>
        {:else if logFailed}<p class="muted">The sync log couldn’t be loaded. <button class="link" onclick={loadLog}>Try again</button></p>{/if}
      {:else}
        <div class="scroll"><table class="log">
          <thead><tr><th>When</th><th>Trigger</th><th>Outcome</th><th>Changes</th><th>Message</th></tr></thead>
          <tbody>
            {#each log.rows as r (r.id)}
              <tr class="o-{r.outcome}" class:open={expanded === r.id}>
                <td class="nowrap">{when(r.at)}</td>
                <td>{r.trigger}{#if r.action !== 'sync'} · {r.action}{/if}</td>
                <td><span class="outcome">{r.outcome}</span></td>
                <td class="nowrap">{counts(r)}</td>
                <td>
                  {r.message ?? ''}
                  {#if typeof r.details?.goal_id === 'string'}<button class="link" onclick={() => openGoal(r.details!.goal_id as string)}>task</button>{/if}
                  {#if typeof r.details?.run_id === 'number'}<a class="link" href="#/settings/agents/{r.details.agent_id}/runs">run</a>{/if}
                  {#if r.details}<button class="link" aria-expanded={expanded === r.id} onclick={() => (expanded = expanded === r.id ? null : r.id)}>{expanded === r.id ? 'less' : 'details'}</button>{/if}
                  {#if expanded === r.id}<pre class="details">{JSON.stringify(r.details, null, 2)}</pre>{/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table></div>
        <ShowOlder list={log} />
      {/if}
    </section>

    <section class="danger-zone">
      {#if confirming}
        <span>{calendar ? `Delete ${item.name}, its calendars, events and links? Goals you made from events stay.`
          : item.kind === 'honcho' ? `Delete ${item.name}? Agents can't remember or recall until you add it again; their memories stay in Honcho.`
          : keptInLoam(item) ? `Delete ${item.name} and ${item.item_count === 1 ? 'its 1 note' : `all ${item.item_count} of its notes`}${vaultOf(item).hidden_paths.length ? ', those in its hidden folders' : ''}, with their images and history? loam has the only copy, so they’re gone for good.`
          : item.kind === 'vault' ? `Delete ${item.name} and loam's clone of it? Nothing is deleted on GitHub or in Obsidian.`
          : item.kind === 'granola' ? `Delete ${item.name} and every meeting loam kept of it? Granola shows only the last 30 days, so older meetings are gone for good. To sign in again, run scripts/granola-login.sh instead: that never needs a delete.`
          : hook ? `Delete ${item.name} and its tokens? Nothing can call it any more; what it brought stays in your Inbox, your Reader or your goals.`
          : pushed ? `Delete ${item.name} and its push tokens? Nothing can push to it any more; what it brought stays in your library.`
          : shelved(item) ? `Delete ${item.name} and loam’s sign-in? Nothing syncs any more; what it brought stays in your library.`
          : `Delete ${item.name} and loam's copy of it? Nothing is deleted where it came from.`}</span>
        {#if keptInLoam(item)}<label class="field"><span>Type {item.name} to delete it</span><input class="input" bind:value={typed} aria-label="Type the name to delete it" autocomplete="off" spellcheck="false" /></label>{/if}
        <button class="btn quiet" onclick={() => { confirming = false; typed = ''; }}>Cancel</button>
        <button class="btn danger" onclick={remove} disabled={keptInLoam(item) && typed.trim() !== item.name}>Delete</button>
      {:else}
        <button class="btn quiet danger" onclick={() => (confirming = true)}><Icon name="trash" size={15} />Delete source</button>
      {/if}
    </section>
  {/if}
</div>

{#snippet nightly()}
  <p class="field hint muted">Syncs every evening at {syncAt}, and when you press Sync now. After a failure it tries again in 1 hour, then 2, 4 and 6.</p>
{/snippet}

{#snippet textField(f: string, p: Text)}
  <label class="field"><span>{p.title ?? f}</span><input class="input" bind:value={chosen[f]} placeholder={p.examples?.[0] ?? ''} required={p.default === undefined}
      aria-label={p.title ?? f} autocomplete="off" spellcheck="false" />
    {#if p.description}<span class="hint muted">{p.description}</span>{/if}</label>
{/snippet}

{#snippet choiceField(f: string, p: Choice)}
  <fieldset class="field"><legend>{p.title ?? f}</legend>
    {#each p.enum as value (value)}<label class="radio"><input type="radio" bind:group={chosen[f]} {value} /> {p.choices[value] ?? value}</label>{/each}
    {#if p.description}<span class="hint muted">{p.description}</span>{/if}
  </fieldset>
{/snippet}

{#snippet readers(s: Source)}
  {#if s.status?.visibility === 'private' && s.status.fork}Restricted: it’s a fork
  {:else if s.status?.visibility === 'private' && s.status.mine}
    <select class="input small" value={shownLevel(s)} aria-label="Level of {s.name}"
      title="Private: no one else can read it, and no app or workflow copies its issues or comments anywhere else. Restricted: others may read it."
      onchange={(e) => patchSource(s, { level: e.currentTarget.value })}>
      <option value="restricted">Restricted</option><option value="private">Private</option>
    </select>
  {:else if s.status?.visibility === 'private'}Restricted: it’s {s.status.owner ? `${s.status.owner}’s` : 'someone else’s'}
  {:else if s.status?.visibility === 'public'}Standard: it’s public
  {:else if s.status?.visibility === 'internal'}Your enterprise
  {:else if s.status?.gone}<span class="muted">Not shown to the token any more</span>
  {:else}<span class="muted">Not checked yet</span>{/if}{#if s.status?.archived}<span class="muted"> · archived</span>{/if}
{/snippet}

{#snippet vaultFields()}
  {#if !local}<label class="field"><span>Repository</span><input class="input mono" bind:value={repo} placeholder="https://github.com/you/notes.git" required aria-label="Repository" autocomplete="off" spellcheck="false" />
    <span class="hint muted">Its https address, as GitHub shows it under Code → HTTPS. No token in it: that's the secret below.</span></label>
  <label class="field"><span>Branch</span><input class="input mono" bind:value={branch} placeholder="the repository's default" aria-label="Branch" autocomplete="off" spellcheck="false" /></label>{/if}
  <label class="field"><span>Hidden from agents</span><textarea class="input mono" rows="3" bind:value={hidden} placeholder={'Personal/\nIn Progress/'} aria-label="Hidden paths"></textarea>
    <span class="hint muted">One folder or note per line. No agent is ever served them; .obsidian, .git and the agents’ own folders are always hidden.</span></label>
  <label class="field"><span>Append-only</span><textarea class="input mono" rows="2" bind:value={appendOnly} placeholder="Knowledge/log.md" aria-label="Append-only paths"></textarea>
    <span class="hint muted">One note per line: a write may only add to its end.</span></label>
  <label class="field"><span>Lint agents’ notes in</span><textarea class="input mono" rows="2" bind:value={linted} placeholder="Knowledge/" aria-label="Lint paths"></textarea>
    <span class="hint muted">One folder per line. An agent’s note in a folder inside one is checked as it’s written: frontmatter, its type’s folder, Related to, Tags and Source. Without frontmatter it’s refused; the rest it’s told. The files at the folder’s top (index, glossary, log) aren’t checked.</span></label>
  <label class="field"><span>Index notes</span><textarea class="input mono" rows="2" bind:value={indexed} placeholder="Knowledge/index.md" aria-label="Index paths"></textarea>
    <span class="hint muted">One note per line. The weekly lint asks that each one kept by hand lists the notes below its folder (the nearest one, with an index per folder) and that its entries still lead somewhere. An index is never checked as a note itself. None: no note is asked to be in one.</span></label>
  <label class="field"><span>Generated by loam</span><textarea class="input mono" rows="2" bind:value={generated} placeholder="Knowledge/index.md" aria-label="Generated indexes"></textarea>
    <span class="hint muted">Index notes, from the list above, that loam writes itself from their notes’ frontmatter after every change: one section per heading, one row per note, sorted. loam rewrites the whole note, so move anything you wrote in it to a note of its own first. Agents can’t write it; you can, until the next change puts it back. Empty: none.</span></label>
  <label class="field"><span>Its section heading</span><input class="input mono" bind:value={section} placeholder={'{type}'} maxlength="300" aria-label="Index section" autocomplete="off" spellcheck="false" />
    <span class="hint muted">Each note goes under this heading: {'{type}'}, any frontmatter field, or {'{folder}'}; {'{type|Other}'} says Other when a note has none. Empty: one list.</span></label>
  <label class="field"><span>Its row</span><input class="input mono" bind:value={row} placeholder={'- {link}: {summary}'} maxlength="300" aria-label="Index row" autocomplete="off" spellcheck="false" />
    <span class="hint muted">One line per note: {'{link}'} (a link to it), {'{title}'}, {'{path}'}, {'{name}'}, {'{folder}'} or any frontmatter field, such as {'{summary}'} or {'{type}'}.</span></label>
  <label class="field"><span>Ask for a summary in</span><textarea class="input mono" rows="2" bind:value={summarized} placeholder="Knowledge/" aria-label="Summary paths"></textarea>
    <span class="hint muted">One folder per line, inside one the vault lints: a note there without a one-line summary: in its frontmatter is told so, and the weekly lint asks for one. Empty: nowhere.</span></label>
  {#if !local}<label class="field"><span>Your commit addresses</span><textarea class="input mono" rows="2" bind:value={ownerEmails} placeholder="you@example.org" aria-label="Your commit addresses"></textarea>
    <span class="hint muted">The email addresses your own commits carry (Obsidian’s git). A note you changed last then shows as yours to agents; anyone else’s, as someone else’s.</span></label>{/if}
  <label class="field"><span>Name in Obsidian</span><input class="input" bind:value={obsidianName} placeholder="Personal" maxlength="200" aria-label="Name in Obsidian" autocomplete="off" spellcheck="false" />
    <span class="hint muted">The vault’s folder name, as Obsidian’s vault switcher shows it. Your other vault’s notes link here by it (obsidian://open?vault=…), and typing [[name: in one of them completes this vault’s notes. Empty: no links across vaults.</span></label>
  <fieldset class="field"><legend>Level</legend>
    <label class="radio"><input type="radio" bind:group={level} value="private" /> Private: only you read it</label>
    <label class="radio"><input type="radio" bind:group={level} value="restricted" /> Restricted: sensitive, but others may read it</label>
    <label class="radio"><input type="radio" bind:group={level} value="standard" /> Standard: not sensitive</label>
    <span class="hint muted">A run that has read a Restricted or Private vault sends messages only to you. Changing the level either way takes the 6-digit code.
      A note tagged #private (in its frontmatter’s tags or its text) is private whatever this level: no agent that reads below private sees it, and no agent can take the tag off. In a vault others read, the tag hides the note from loam’s agents only, not from the people who read the repository.</span>
  </fieldset>
{/snippet}

<style>
  .page { display: flex; flex-direction: column; gap: var(--s6); }
  .page > :global(header.head) { margin-bottom: 0; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s3); }
  .status { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-sm); color: var(--ink-3); }
  .page > .notice { margin-top: calc(-1 * var(--s3)); }
  .page > .notice + .notice { margin-top: calc(-1 * var(--s5)); }
  .keep { display: grid; gap: var(--s2); justify-items: start; }
  .keep p { margin: 0; }
  .steps { margin: 0; padding: 0 0 0 var(--s4); display: flex; gap: var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  .steps .done { color: var(--ink-3); text-decoration: line-through; }
  .steps .now { color: var(--accent); font-weight: 600; }
  .form { display: flex; flex-direction: column; gap: var(--s3); }
  .field { display: grid; gap: 6px; border: 0; margin: 0; padding: 0; }
  .field > span:first-child, legend { padding: 0; font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .input { max-width: 420px; }
  .form .input:not(.num, .small) { width: 100%; }
  .input.num { width: 90px; max-width: 90px; }
  .input.small { height: 28px; font-size: var(--fs-sm); max-width: 220px; }
  .mono { font-family: var(--mono); }
  .row { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .radio { display: inline-flex; align-items: center; gap: 6px; margin-right: var(--s4); }
  .hint { font-size: var(--fs-xs); }
  .hint-line { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .actions { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .actions .btn { text-decoration: none; }
  .check { font-size: var(--fs-sm); color: var(--danger); }
  .check.ok { color: var(--ok); }
  .checks { margin: 0; padding: 0; list-style: none; display: grid; gap: 2px; }
  /* The nightly dream's last outcomes: one a line, its time, then what came of it; a refusal is yours to act on. */
  .dreams { margin: 0; padding: 0; list-style: none; display: grid; gap: 2px; max-width: 560px; font-size: var(--fs-sm); color: var(--ink-2); }
  .dreams li { display: grid; grid-template-columns: 10em minmax(0, 1fr); column-gap: var(--s3); }
  .dreams time { color: var(--ink-3); font-variant-numeric: tabular-nums; }
  .dreams .refused { color: var(--warn); font-weight: 600; }
  .dreams span { overflow-wrap: anywhere; }
  .dreams .refused time { color: inherit; }
  .vault { display: grid; grid-template-columns: max-content 1fr; gap: var(--s1) var(--s4); margin: var(--s3) 0 0; font-size: var(--fs-sm); }
  .vault dt { color: var(--ink-3); }
  .vault dd { margin: 0; overflow-wrap: anywhere; }
  .allowed { margin: var(--s4) 0 0; font-size: var(--fs-sm); }
  .allowed h3 { margin: 0 0 var(--s2); font-size: var(--fs-sm); }
  .allowed ul { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s1); }
  .allowed li { display: flex; flex-wrap: wrap; gap: var(--s2); align-items: baseline; overflow-wrap: anywhere; }
  .danger-text { color: var(--danger); }
  textarea.input { height: auto; padding-block: var(--s2); resize: vertical; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); margin-bottom: var(--s3); }
  .head h2 { margin: 0; }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); letter-spacing: 0.06em; text-transform: uppercase; padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  td { padding: var(--s2) var(--s2) var(--s2) 0; border-bottom: 1px solid var(--line); vertical-align: top; font-size: var(--fs-sm); }
  .swatch { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--c); margin-right: 6px; }
  .nowrap { white-space: nowrap; }
  .outcome { font-weight: 600; text-transform: capitalize; }
  .o-error .outcome, .o-conflict .outcome { color: var(--danger); }
  .o-warning .outcome { color: var(--warn); }
  .o-ok .outcome { color: var(--ok); }
  .link { border: 0; background: none; padding: 0 2px; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: inherit; }
  .details { margin: var(--s2) 0 0; padding: var(--s2); border-radius: var(--radius); background: var(--hover); font: var(--fs-xs) / 1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 300px; overflow: auto; }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  /* A wide table scrolls on its own on a phone, so every column and control stays. */
  .scroll { overflow-x: auto; }
  .scroll table { min-width: 560px; }
</style>
