// An agent's rights in plain words: what it can see, change and send, read the same way on its page and in the
// preview before you save; the guided flow's jobs and choices; what a change widens; and whether saving it takes the
// 6-digit code. Loam's terms (scopes, grants, clearance) are behind "Show loam's terms". Nothing here decides anything:
// the server judges every save (loam/agents.py), and this mirrors its rules so the screens can say them first.
import { aboveClearance, clearanceNeeds, definitionLevel, githubReach, githubText, grantLevel, LEVEL_MEANS, LEVEL_NAMES, LEVELS, NEW_AGENT, writeRefused,
  type AgentForm, type Definition, type GitHubAccount, type GitHubRepo, type GrantTarget, type Levelled, type OwnLevels, type SourceLevel,
  type VaultTarget } from './agents';

/** What an agent may do, the part of its definition the flow changes. */
export type Rights = Pick<Definition, 'scopes' | 'grants' | 'vault_grants' | 'github_grants' | 'clearance'>;
/** What rights are judged against: your accounts, vaults and GitHub, loam's own levels, the calendars all goals reads,
 *  and whether there's a profile to hand an agent cleared for it (GET /levels/reach). */
export type RightsData = {
  accounts: GrantTarget[]; vaults: VaultTarget[]; github: { accounts: GitHubAccount[]; repos: GitHubRepo[] }; own: OwnLevels;
  calendars: Levelled[]; profileHeld: boolean;
};

export const rightsOf = (d: Rights): Rights =>
  ({ scopes: [...d.scopes], grants: d.grants ?? [], vault_grants: d.vault_grants ?? [], github_grants: d.github_grants ?? [], clearance: d.clearance });

/** The agent page's draft with these rights in it: the flow edits the same draft as Profile and Access. */
export function intoForm(f: AgentForm, r: Rights): AgentForm {
  const s = r.scopes;
  return { ...f, reads: s.includes('read') ? 'read' : s.includes('assigned') ? 'assigned' : '', write: s.includes('write'), calendar: s.includes('calendar'),
    contacts: s.includes('contacts'), reading: s.includes('reading'), grants: r.grants.map((g) => ({ ...g })), vaultGrants: r.vault_grants.map((g) => ({ ...g })),
    githubGrants: r.github_grants.map((g) => ({ ...g, repos: g.repos && [...g.repos] })), clearance: r.clearance };
}

/** A new agent's rights: only the goals you give it, which it reports back on, and nothing else, at its clearance.
 *  What its chosen jobs suggest comes on top. */
export const NO_RIGHTS: Rights = { scopes: ['assigned', 'write'], grants: [], vault_grants: [], github_grants: [], clearance: NEW_AGENT };

// --- the choices, one row per thing an agent may be given ---------------------------------------------------------------

/** A choice on a row: its value, what it says, one line on what it means, and the level of what it reads. */
export type Choice = { v: string; say: string; means: string; level: SourceLevel };
export type Row = { key: string; what: string; choices: Choice[] };

const has = (r: Rights, s: string) => r.scopes.includes(s as Rights['scopes'][number]);
const reposOf = (data: RightsData, accountId: number) => data.github.repos.filter((x) => x.account_id === accountId && !x.archived);
const topLevel = (levels: SourceLevel[]): SourceLevel => definitionLevel(levels.map((level) => ({ name: '', level })));

/** The goals choices: `own` (assigned and write: the goals you give it, at standard, your share), `all` (read and
 *  write), and the two an agent may hold from before that the flow never offers new: `write` (write only) and `read`
 *  (read only). Ordered narrow to wide. */
const GOALS = ['write', 'own', 'read', 'all'] as const;
function goalsValue(r: Rights): string {
  if (has(r, 'read')) return has(r, 'write') ? 'all' : 'read';
  return has(r, 'assigned') ? 'own' : 'write';
}

/** Every row there is, for these data: your goals, calendar, reading and contacts, then each account the agent may be
 *  granted, each vault, and each GitHub account with a repository switched on (or a grant already). */
export function rows(r: Rights, data: RightsData, agentId: number | null): Row[] {
  const goals = goalsValue(r);
  const out: Row[] = [{ key: 'goals', what: 'Your goals', choices: [
    ...(goals === 'write' ? [{ v: 'write', say: 'Sees none of your goals, only adds them', means: 'As now: it adds and changes goals, and never reads one back.', level: 'standard' as const }] : []),
    { v: 'own', say: 'Only the goals you give it', means: 'The goals you assign it or mention it on. It reports back on those, and changes nothing else.', level: 'standard' },
    ...(goals === 'read' ? [{ v: 'read', say: 'All your goals, without changing them', means: 'As now: it reads every goal and comment, and changes none.', level: data.own.goals }] : []),
    { v: 'all', say: 'All your goals', means: 'Every goal and comment, and your calendars’ events; it can change any goal.', level: topLevel([data.own.goals, ...data.calendars.map((c) => c.level)]) },
  ] }];
  out.push({ key: 'calendar', what: 'Your calendars', choices: [
    { v: 'none', say: 'Can’t change your calendars', means: 'It adds no events.', level: 'standard' },
    { v: 'on', say: 'Can add and change events', means: 'Only in calendars set to read and write, and only the events loam made.', level: 'standard' },
  ] });
  out.push({ key: 'reading', what: 'Your reading', choices: [
    { v: 'none', say: 'Can’t see your reading', means: 'It reads none of your articles.', level: 'standard' },
    { v: 'on', say: 'Can read your articles and highlights', means: 'Your library: articles, newsletters and highlights. It never changes them.', level: data.own.reading },
  ] });
  out.push({ key: 'contacts', what: 'Your contacts', choices: [
    { v: 'none', say: 'Can’t see your contacts', means: 'It knows nobody’s details.', level: 'standard' },
    { v: 'on', say: 'Can see and update your contacts', means: 'Other people’s details; it adds and changes them, and never deletes one. loam lets an agent see them only with all your goals.', level: data.own.contacts },
  ] });
  for (const a of data.accounts) {
    const levels = grantLevel(a, agentId, 'send') ? LEVELS.slice(0, LEVELS.indexOf(grantLevel(a, agentId, 'send')!) + 1) : [];
    if (!levels.length) continue;
    const say = { read: ['Can read it', 'It reads what arrives; it sends nothing.'], draft: ['Can read it and draft messages', 'Each message it drafts waits for you in your Inbox.'],
      send: ['Can send to people on its list', 'It sends to the people on its list; anything else waits for you.'] } as const;
    out.push({ key: `account:${a.id}`, what: a.name, choices: [
      { v: 'none', say: 'Can’t see it', means: 'It never reads or sends through it.', level: 'standard' },
      ...levels.map((l) => ({ v: l, say: say[l][0], means: say[l][1], level: a.level })),
    ] });
  }
  for (const v of data.vaults) {
    out.push({ key: `vault:${v.id}`, what: `${v.name} (notes)`, choices: [
      { v: 'none', say: 'Can’t see these notes', means: 'It reads none of them.', level: 'standard' },
      { v: 'read', say: 'Can read them', means: 'It lists, searches and reads them, never those in hidden paths.', level: v.source_level },
      ...(v.level === 'write' ? [{ v: 'write', say: 'Can read and change them', means: 'It adds and changes notes; each change shows in the vault’s history. Renaming and deleting stay yours.', level: v.source_level }] : []),
    ] });
  }
  for (const a of data.github.accounts) {
    const grant = r.github_grants.find((g) => g.account_id === a.id);
    const reach = grant ? githubReach([grant], data.github.repos) : reposOf(data, a.id);
    if (!reach.length && !grant) continue;
    const level = topLevel(reach.map((x) => x.level));
    out.push({ key: `github:${a.id}`, what: `GitHub: ${a.name}`, choices: [
      { v: 'none', say: 'Can’t see it', means: 'It reads nothing there.', level: 'standard' },
      { v: 'read', say: 'Can read issues and pull requests', means: 'With their comments, diffs, reviews and CI; it posts nothing.', level },
      { v: 'act', say: 'Can read, and ask to post as you', means: 'Each comment, label or review it wants to post as you waits for you, unless you allowed that kind always.', level },
    ] });
  }
  return out;
}

/** The value a row has in these rights. */
export function valueOf(r: Rights, key: string): string {
  if (key === 'goals') return goalsValue(r);
  if (key === 'calendar' || key === 'reading' || key === 'contacts') return has(r, key) ? 'on' : 'none';
  const [kind, raw] = key.split(':');
  const id = Number(raw);
  if (kind === 'account') return r.grants.find((g) => g.account_id === id)?.level ?? 'none';
  if (kind === 'vault') return r.vault_grants.find((g) => g.vault_id === id)?.level ?? 'none';
  return r.github_grants.find((g) => g.account_id === id)?.level ?? 'none';
}

/** Where a value stands on its row, narrow (0) to wide. */
export function rank(key: string, v: string): number {
  if (key === 'goals') return GOALS.indexOf(v as (typeof GOALS)[number]);
  const order: Record<string, string[]> = { account: ['none', ...LEVELS], vault: ['none', 'read', 'write'], github: ['none', 'read', 'act'] };
  return (order[key.split(':')[0]] ?? ['none', 'on']).indexOf(v);
}
/** What a goals choice lets it see and change, each none (0), its own (1) or all (2) (loam/goals.py check_write): `write`
 *  changes any goal and sees none, `read` sees every one and changes none, so neither is narrower than `own`. */
const GOAL_REACH: Record<string, [see: number, change: number]> = { write: [0, 2], own: [1, 1], read: [2, 0], all: [2, 2] };
/** Whether `to` lets it do anything `from` didn't: on your goals, more to see or more to change, as they're no one line
 *  (all your goals read only to the goals you give it is wider: it changes them then); elsewhere, further along the row. */
export function widens(key: string, from: string, to: string): boolean {
  if (key !== 'goals') return rank(key, to) > rank(key, from);
  const [a, b] = [GOAL_REACH[from] ?? [0, 0], GOAL_REACH[to] ?? [0, 0]];
  return b[0] > a[0] || b[1] > a[1];
}
/** The narrowest a row can be: only the goals you give it, or nothing. */
export const floor = (key: string) => (key === 'goals' ? 'own' : 'none');

const ORDER = ['read', 'assigned', 'write', 'calendar', 'contacts', 'reading'];
const withScopes = (r: Rights, on: string[], off: string[]): Rights['scopes'] =>
  ORDER.filter((s) => on.includes(s) || (has(r, s) && !off.includes(s))) as Rights['scopes'];

/** These rights with one row set to `v`, as loam allows them together: contacts only with all goals (so all goals
 *  comes with them, and goes back to yours only without them), calendar events only with write. A grant keeps what it
 *  was narrowed to; a new GitHub grant names the repositories switched on now, not those you switch on later. */
export function withValue(r: Rights, key: string, v: string, data: RightsData): Rights {
  const [kind, raw] = key.split(':');
  const id = Number(raw);
  if (key === 'goals') {
    const scopes = { write: ['write'], own: ['assigned', 'write'], read: ['read'], all: ['read', 'write'] }[v] ?? ['assigned', 'write'];
    const off = ['read', 'assigned', 'write', ...(scopes.includes('read') ? [] : ['contacts']), ...(scopes.includes('write') ? [] : ['calendar'])];
    return { ...r, scopes: withScopes(r, scopes, off) };
  }
  if (key === 'contacts') return { ...r, scopes: v === 'on' ? withScopes(r, ['read', 'contacts', ...(has(r, 'read') ? [] : ['write'])], ['assigned']) : withScopes(r, [], ['contacts']) };
  if (key === 'calendar') return { ...r, scopes: v === 'on' ? withScopes(r, ['calendar', 'write'], []) : withScopes(r, [], ['calendar']) };
  if (key === 'reading') return { ...r, scopes: v === 'on' ? withScopes(r, ['reading'], []) : withScopes(r, [], ['reading']) };
  if (kind === 'account') {
    const was = r.grants.find((g) => g.account_id === id);
    const rest = r.grants.filter((g) => g.account_id !== id);
    return { ...r, grants: [...rest, ...(v === 'none' ? [] : [{ account_id: id, level: v as (typeof LEVELS)[number], resources: was?.resources ?? null }])].sort((p, q) => p.account_id - q.account_id) };
  }
  if (kind === 'vault') {
    const rest = r.vault_grants.filter((g) => g.vault_id !== id);
    return { ...r, vault_grants: [...rest, ...(v === 'none' ? [] : [{ vault_id: id, level: v as 'read' | 'write' }])].sort((p, q) => p.vault_id - q.vault_id) };
  }
  const was = r.github_grants.find((g) => g.account_id === id);
  const rest = r.github_grants.filter((g) => g.account_id !== id);
  const repos = was ? was.repos : reposOf(data, id).map((x) => x.id);
  return { ...r, github_grants: [...rest, ...(v === 'none' ? [] : [{ account_id: id, level: v as 'read' | 'act', repos }])].sort((p, q) => p.account_id - q.account_id) };
}

/** What an account's or a GitHub account's grant reaches: the folders or repositories it was narrowed to, null for all
 *  of them; undefined without a grant. */
function reachOf(r: Rights, key: string): number[] | null | undefined {
  const [kind, raw] = key.split(':');
  const id = Number(raw);
  if (kind === 'account') { const g = r.grants.find((x) => x.account_id === id); return g && (g.resources ?? null); }
  if (kind === 'github') { const g = r.github_grants.find((x) => x.account_id === id); return g && g.repos; }
  return undefined;
}
/** Whether reach `a` holds all of `b` (null: everything). */
const covers = (a: number[] | null, b: number[] | null) => a === null || (b !== null && b.every((x) => a.includes(x)));

/** These rights with each account and GitHub grant that `from` holds narrowed as it is there: the flow chooses levels,
 *  never what a grant reaches, so a grant taken away and given back (its row, or its job unticked and ticked again)
 *  never comes back on the whole account or every repository. */
export const keptReach = (r: Rights, from: Rights): Rights => ({ ...r,
  grants: r.grants.map((g) => { const was = from.grants.find((x) => x.account_id === g.account_id); return was ? { ...g, resources: was.resources ?? null } : g; }),
  github_grants: r.github_grants.map((g) => { const was = from.github_grants.find((x) => x.account_id === g.account_id); return was ? { ...g, repos: was.repos && [...was.repos] } : g; }) });

// --- jobs ------------------------------------------------------------------------------------------------------------------

/** A job the flow starts from: what it suggests on each row, each at the narrowest that does it, and why it can't be
 *  picked yet when there's nothing to do it with. */
export type Job = { id: string; name: string; say: string; suggest: (data: RightsData, agentId: number | null) => Record<string, string>; missing?: (data: RightsData) => string };
const each = <T>(xs: T[], key: (x: T) => string, v: string) => Object.fromEntries(xs.map((x) => [key(x), v]));
export const JOBS: Job[] = [
  { id: 'plan', name: 'Plan my days and weeks', say: 'Works on the goals you give it and reports back on them.', suggest: () => ({ goals: 'own', calendar: 'none' }) },
  { id: 'notes', name: 'Keep my notes tidy', say: 'Reads your notes. Letting it change them is a wider choice, in the next step.',
    suggest: (d) => each(d.vaults, (v) => `vault:${v.id}`, 'read'), missing: (d) => (d.vaults.length ? '' : 'No notes yet: add a vault in Settings → Sources first.') },
  { id: 'reading', name: 'Help with my reading', say: 'Reads your articles and highlights.', suggest: () => ({ reading: 'on' }) },
  { id: 'mail', name: 'Help with my mail and chat', say: 'Reads your mailboxes and chat accounts. It sends nothing unless you choose so next.',
    suggest: (d, id) => each(d.accounts.filter((a) => grantLevel(a, id, 'read')), (a) => `account:${a.id}`, 'read'),
    missing: (d) => (d.accounts.length ? '' : 'No mailboxes or chat accounts yet: add one in Settings → Channels first.') },
  { id: 'github', name: 'Work on GitHub', say: 'Reads issues and pull requests; each post as you waits for you.',
    suggest: (d) => each(d.github.accounts.filter((a) => reposOf(d, a.id).length), (a) => `github:${a.id}`, 'act'),
    missing: (d) => (d.github.accounts.some((a) => reposOf(d, a.id).length) ? '' : 'No GitHub repositories yet: add an account in Settings → Sources first.') },
  { id: 'contacts', name: 'Look after my contacts', say: 'Sees and updates your contacts. loam lets it only with all your goals.', suggest: () => ({ contacts: 'on', goals: 'all' }) },
];

/** What the ticked jobs suggest on each row: the widest any of them suggests. */
export function suggested(jobs: string[], data: RightsData, agentId: number | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const job of JOBS.filter((j) => jobs.includes(j.id))) {
    for (const [k, v] of Object.entries(job.suggest(data, agentId))) if (out[k] === undefined || rank(k, v) > rank(k, out[k])) out[k] = v;
  }
  return out;
}

/** The jobs an agent already does, to start its flow from: each whose suggestion it holds at least, past the narrowest,
 *  on a row of its own (all your goals alone isn't looking after contacts); planning, once it adds events. */
export const jobsOf = (r: Rights, data: RightsData, agentId: number | null): string[] =>
  JOBS.filter((j) => Object.entries(j.suggest(data, agentId)).some(([k, v]) => k !== 'goals' && v !== floor(k) && rank(k, valueOf(r, k)) >= rank(k, v))
    || (j.id === 'plan' && has(r, 'calendar'))).map((j) => j.id);

/** A job ticked or not. Ticked, each row it suggests at least that. Unticked, each row no other ticked job suggests back
 *  to where it was when the flow opened (`from`; a new agent's: NO_RIGHTS): a row the job raised, to what it was; one
 *  the agent held at least as widely already, which is the job itself, to nothing. Your goals go back to where they
 *  were whatever the job asked of them, as a job only needs them (contacts all of them): taking contacts away keeps
 *  all your goals, and a read-only agent doesn't come to change goals. */
export function withJob(r: Rights, jobs: string[], job: string, on: boolean, data: RightsData, agentId: number | null, from: Rights = NO_RIGHTS): Rights {
  const now = on ? [...jobs, job] : jobs.filter((j) => j !== job);
  const want = suggested(now, data, agentId);
  const mine = JOBS.find((j) => j.id === job)!.suggest(data, agentId);
  let out = r;
  for (const [k, v] of Object.entries(mine)) {
    if (on && rank(k, valueOf(out, k)) < rank(k, v)) out = withValue(out, k, v, data);
    if (on || (k !== 'goals' && want[k] !== undefined)) continue;
    const was = valueOf(from, k);
    // Your goals are asked for by two jobs (planning: yours; contacts: all), so they go back to where they were raised
    // only as far as a job still ticked asks, as ticking it did: contacts unticked beside planning is yours again.
    const back = k === 'goals' ? (want[k] !== undefined && rank(k, want[k]) > rank(k, was) ? want[k] : was) : rank(k, was) < rank(k, v) ? was : floor(k);
    if (valueOf(out, k) !== back) out = withValue(out, k, back, data);
  }
  return out;
}

/** The rows the flow's second step shows: your goals always, then each a ticked job suggests or the agent holds. */
export function shownRows(r: Rights, jobs: string[], data: RightsData, agentId: number | null): Row[] {
  const want = suggested(jobs, data, agentId);
  return rows(r, data, agentId).filter((row) => row.key === 'goals' || want[row.key] !== undefined || valueOf(r, row.key) !== floor(row.key));
}

// --- clearance and the code ------------------------------------------------------------------------------------------------

const asDefinition = (r: Rights) => ({ scopes: r.scopes, grants: r.grants, vault_grants: r.vault_grants, github_grants: r.github_grants });
/** What these rights read, each with its level (lib/agents clearanceNeeds, loam/agents.py needs). */
export const needsOf = (r: Rights, data: RightsData, agentId: number | null): Levelled[] =>
  clearanceNeeds(asDefinition(r), { accounts: data.accounts, vaults: data.vaults, repos: data.github.repos, own: data.own, calendars: data.calendars }, agentId);

/** The clearance the flow saves: what the agent had, raised to what its rights read when they read more. The flow never
 *  lowers it: lowering takes the code too, and is on Access. */
export function flowClearance(start: SourceLevel, r: Rights, data: RightsData, agentId: number | null): SourceLevel {
  const need = definitionLevel(needsOf(r, data, agentId));
  return aboveClearance(need, start) ? need : start;
}

/** Whether saving takes the 6-digit code, as the server decides it (loam/agents.py post_agent, patch_agent): a new
 *  agent at any clearance but NEW_AGENT, a saved one whose clearance changes, either way. `saved`: null for a new one. */
export const codeNeeded = (saved: SourceLevel | null, clearance: SourceLevel): boolean => clearance !== (saved ?? NEW_AGENT);

// --- the summary ------------------------------------------------------------------------------------------------------------

/** One sentence below the summary: a grant that does nothing now (off: its account is switched off; refused: above
 *  what the agent may read), one limited by what it reads, or what its level means. */
export type Note = { kind: 'off' | 'refused' | 'limited' | 'level'; text: string };
export type Summary = { see: string[]; change: string[]; send: string[]; ask: string[]; level: SourceLevel; notes: Note[]; terms: string[] };

const lower = (l: SourceLevel) => LEVEL_NAMES[l].toLowerCase();
export const listed = (xs: string[]) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}`);

/** What an agent with these rights can see, change, and send or post to, and what it asks you first for, in plain words,
 *  with anything switched off or refused said below. The agent's page shows it for what's saved; the flow, for what will be. */
export function rightsSummary(r: Rights, data: RightsData, agentId: number | null, name: string): Summary {
  const who = name.trim() || 'This agent';
  const clearance = r.clearance;
  const ok = (level: SourceLevel) => !aboveClearance(level, clearance);
  const see: string[] = [];
  const change: string[] = [];
  const sendTo: string[] = [];
  const ask: string[] = [];
  const notes: Note[] = [];
  const reads: { what: string; level: SourceLevel }[] = [];
  const refuse = (what: string, level: SourceLevel, they = 'it’s') =>
    notes.push({ kind: 'refused', text: `Refused: ${what}. ${they[0].toUpperCase() + they.slice(1)} ${lower(level)}, and ${who} may read up to ${lower(clearance)}, so it reads nothing there.` });

  const goals = goalsValue(r);
  if (goals === 'own') {
    see.push('the goals you give it, and those it’s mentioned on');
    change.push('the goals you give it, to report back');
  } else if (goals === 'read' || goals === 'all') {
    const level = data.own.goals;
    if (ok(level)) {
      see.push(`all your goals and comments${data.calendars.length ? ', and your calendars’ events' : ''}`);
      reads.push({ what: 'all your goals', level });
      for (const c of data.calendars) if (ok(c.level)) reads.push({ what: c.name, level: c.level });
    } else refuse('all your goals', level, 'they’re');
    if (goals === 'all') change.push('any goal');
  } else change.push('goals, without reading them back');
  if (has(r, 'calendar') && has(r, 'write')) change.push('events in calendars set to read and write, only those loam made');
  if (has(r, 'contacts')) {
    if (ok(data.own.contacts)) {
      see.push('your contacts');
      if (has(r, 'write')) change.push('your contacts, never deleting one');
      reads.push({ what: 'your contacts', level: data.own.contacts });
    } else refuse('your contacts', data.own.contacts, 'they’re');
  }
  if (has(r, 'reading')) {
    if (ok(data.own.reading)) {
      see.push('your articles, newsletters and highlights');
      reads.push({ what: 'your reading', level: data.own.reading });
    } else refuse('your reading', data.own.reading);
  }
  if (data.profileHeld && ok(data.own.profile_read)) {
    see.push('what loam knows about you');
    reads.push({ what: 'what loam knows about you', level: data.own.profile_read });
  }

  const sends: string[] = [];
  for (const g of r.grants) {
    const a = data.accounts.find((x) => x.id === g.account_id);
    const level = a && grantLevel(a, agentId, g.level);
    if (!a || !level) continue;
    if (!ok(a.level)) { refuse(a.name, a.level); continue; }
    reads.push({ what: a.name, level: a.level }); // switched off, it still counts: it can be switched on at any time
    if (!a.enabled) { notes.push({ kind: 'off', text: `Switched off: ${a.name}. ${who} may use it as soon as the account is switched on again.` }); continue; }
    const only = g.resources?.length ? ` (${a.resources.filter((x) => g.resources!.includes(x.id)).map((x) => x.name).join(', ')})` : '';
    see.push(`${a.name}${only}`);
    if (level === 'draft') ask.push(`every message it drafts through ${a.name}`);
    if (level === 'send') {
      sends.push(`people on its list, through ${a.name}`);
      ask.push(`messages through ${a.name} to anyone not on its list`);
    }
  }
  const writable: { name: string; level: SourceLevel }[] = [];
  for (const g of r.vault_grants) {
    const v = data.vaults.find((x) => x.id === g.vault_id);
    if (!v) continue;
    if (!ok(v.source_level)) { refuse(`the notes in ${v.name}`, v.source_level, 'they’re'); continue; }
    see.push(`the notes in ${v.name}`);
    reads.push({ what: `the notes in ${v.name}`, level: v.source_level });
    if (g.level === 'write' && v.level === 'write') writable.push({ name: v.name, level: v.source_level });
  }
  const posts: GitHubRepo[] = [];
  for (const g of r.github_grants) {
    const a = data.github.accounts.find((x) => x.id === g.account_id);
    if (!a) continue;
    const reach = githubReach([g], data.github.repos);
    const over = reach.filter((x) => !ok(x.level));
    for (const x of over) refuse(x.name, x.level);
    const live = reach.filter((x) => ok(x.level));
    for (const x of live) reads.push({ what: x.name, level: x.level });
    if (!a.enabled) { notes.push({ kind: 'off', text: `Switched off: GitHub ${a.name}. ${who} may use it as soon as the account is switched on again.` }); continue; }
    if (!live.length && reach.length) continue;
    see.push(`issues and pull requests on ${live.length ? listed(live.map((x) => x.name)) : githubText(g, data.github.repos)}`);
    if (g.level === 'act') posts.push(...live);
  }

  const level = topLevel(reads.map((x) => x.level));
  for (const w of writable) {
    if (writeRefused(level, 'write', { source_level: w.level, level: 'write' })) {
      notes.push({ kind: 'limited', text: `Limited: the notes in ${w.name} are ${lower(w.level)}, and ${who} reads ${lower(level)} things, so a run changes them only until it reads something above ${lower(w.level)}.` });
    } else change.push(`the notes in ${w.name}`);
  }
  const postable = posts.filter((x) => !aboveClearance(level, x.level));
  for (const x of posts.filter((p) => aboveClearance(level, p.level))) {
    notes.push({ kind: 'limited', text: `Limited: ${x.name} is ${lower(x.level)}, and ${who} reads ${lower(level)} things, so a run posts there only until it reads something above ${lower(x.level)}.` });
  }
  if (posts.length) ask.push(`each comment, label or review it posts on GitHub as you, unless you allowed that kind always`);

  if (level !== 'standard') sendTo.push(`only you, because it reads ${lower(level)} things`);
  else sendTo.push(...(sends.length ? ['you', ...sends] : ['only you']));
  if (posts.length) sendTo.push(`GitHub, as you, on ${listed(posts.map((x) => x.name))}${postable.length < posts.length ? ' (limited, below)' : ''}`);
  if (level !== 'standard') {
    const what = reads.filter((x) => x.level === level).map((x) => x.what);
    notes.unshift({ kind: 'level', text: `${who} reads ${lower(level)} things: ${listed(what)}. ${LEVEL_NAMES[level]}: ${LEVEL_MEANS[level]}` });
  }

  const terms = [`scopes: ${r.scopes.join(', ') || 'none'}`,
    ...r.grants.map((g) => `grants: ${data.accounts.find((a) => a.id === g.account_id)?.name ?? `account ${g.account_id}`} = ${g.level}${g.resources ? ' (some)' : ''}`),
    ...r.vault_grants.map((g) => `vault_grants: ${data.vaults.find((v) => v.id === g.vault_id)?.name ?? `vault ${g.vault_id}`} = ${g.level}`),
    ...r.github_grants.map((g) => `github_grants: ${data.github.accounts.find((a) => a.id === g.account_id)?.name ?? `account ${g.account_id}`} = ${g.level}, ${g.repos === null ? 'every repository' : githubText(g, data.github.repos)}`),
    `clearance: ${clearance}`, `reads at: ${level}`];
  return { see, change, send: sendTo, ask, level, notes, terms };
}

// --- what changes -------------------------------------------------------------------------------------------------------

export type Change = { what: string; from: string; to: string; wider: boolean };

/** The rest of a definition, each in plain words: what a save sends besides its rights. */
const OTHER: Record<Exclude<keyof Definition, keyof Rights>, string> = {
  name: 'its name', description: 'its description', soul_md: 'its instructions', runtime: 'its runtime', provider: 'what it runs on', model: 'its model',
  builtin_tools: 'the tools it may use', skills: 'its skills', max_runs_per_day: 'its runs per day', max_chats_per_day: 'its chat turns per day',
  max_sends_per_hour: 'how many messages it may send an hour', max_cost_usd: 'its cost limit per run', keep_transcripts: 'whether it keeps transcripts',
  keep_memories: 'whether it keeps memories',
};
/** The changes besides its rights that a save sends too (made on Profile or Access, not saved yet), in plain words: the
 *  flow saves the page's one draft, so its preview names them rather than send them unsaid. */
export const otherChanges = (saved: Definition, draft: Definition): string[] =>
  (Object.keys(OTHER) as (keyof typeof OTHER)[]).filter((k) => JSON.stringify(draft[k]) !== JSON.stringify(saved[k])).map((k) => OTHER[k]);


/** What a save changes, row by row in plain words, each wider or narrower, then the clearance's change. `before`: what's
 *  saved (a new agent's: NO_RIGHTS). */
export function rightsDiff(before: Rights, after: Rights, data: RightsData, agentId: number | null): Change[] {
  const all = new Map([...rows(before, data, agentId), ...rows(after, data, agentId)].map((row) => [row.key, row]));
  const out: Change[] = [];
  // What it reaches there, when only that changed or it changed too: the folders or repositories, else all of them.
  const where = (r: Rights, key: string) => {
    const reach = reachOf(r, key);
    if (reach === undefined) return '';
    if (key.startsWith('github:')) return ` (${githubText({ account_id: 0, level: 'read', repos: reach }, data.github.repos)})`;
    const a = data.accounts.find((x) => `account:${x.id}` === key);
    return reach === null ? ' (all of it)' : ` (only ${a?.resources.filter((x) => reach.includes(x.id)).map((x) => x.name).join(', ') || `${reach.length} of its folders`})`;
  };
  const said = (r: Rights, key: string, reach: boolean) => {
    const v = valueOf(r, key);
    return (rows(r, data, agentId).find((x) => x.key === key)?.choices.find((c) => c.v === v)?.say ?? v) + (reach ? where(r, key) : '');
  };
  for (const [key, row] of all) {
    const [b, a] = [valueOf(before, key), valueOf(after, key)];
    const [rb, ra] = [reachOf(before, key), reachOf(after, key)];
    const both = rb !== undefined && ra !== undefined;
    const reach = both && !(covers(rb, ra) && covers(ra, rb)); // a grant kept, on more or fewer folders or repositories
    if (a !== b || reach) out.push({ what: row.what, from: said(before, key, reach), to: said(after, key, reach), wider: widens(key, b, a) || (both && !covers(rb, ra)) });
  }
  if (after.clearance !== before.clearance) {
    out.push({ what: 'The most private things it may read', from: LEVEL_NAMES[before.clearance], to: LEVEL_NAMES[after.clearance], wider: aboveClearance(after.clearance, before.clearance) });
  }
  return out;
}
