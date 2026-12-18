// Add to knowledge's guided setup (KnowledgeSetup.svelte): which of its steps the server's status still asks for, the
// one body Set it up sends (POST /reading/knowledge/setup, loam.knowledge_setup), the curator's vault grants as the
// server widens them, and what each answer says in words. Nothing here decides anything: the server judges the setup
// again, all or nothing, and this mirrors it so each step can say first what it will do.
import { aboveClearance, SOURCE_LEVELS, type Agent, type Runtime, type SourceLevel, type VaultGrant, type VaultTarget } from './agents';
import { ago, exact } from './format';
import type { Day } from './store.svelte';

export type Item = { item: string; text: string; fixable: boolean; vault_id?: number; level?: SourceLevel };
export type JobSource = { vault_id: number; patterns: string[]; target_vault_id: number };
export type Status = {
  agents_exist: boolean; complete: boolean; available: boolean; missing: Item[];
  job: { id: number; name: string; agent_id: number; sources: JobSource[]; reader_vault_id: number | null } | null;
  agent: { id: number; name: string } | null;
  vault: { id: number; name: string; lint_paths: string[] } | null;
  lint_job: { id: number; vault_id: number; agent_id: number } | null;
  soul?: string; // GET only: the curator's soul loam ships
};
export type LintJob = { id: number; vault_id: number; agent_id: number };

export type StepName = 'where' | 'notes' | 'curator' | 'access' | 'chief' | 'when' | 'check';

const has = (s: Status, ...keys: string[]) => s.missing.some((i) => keys.includes(i.item));

/** What the setup can't fix (a paused agent, a read-only vault, a task's ceiling): yours to change in Settings first,
 *  and while any is there, Set it up would change nothing (`409 setup_incomplete`). */
export const blockers = (s: Status): Item[] => s.missing.filter((i) => !i.fixable);

/** The steps still to do, in order: only those the status finds missing. Check and set up is always the last. `lint`:
 *  whether the setup makes the vault lint's task (`tasksMade`). A vault chosen anew for a live curator is a write grant
 *  it gets: What it may do says so. */
export function stepsFor(s: Status, lint = tasksMade(s, null, null).lint): StepName[] {
  const fresh = !s.job; // no job: everything is chosen anew
  const curator = !s.agent; // no live curator: a new one, or one you have
  return ([
    ['where', fresh || has(s, 'vault', 'lint_paths')],
    ['notes', fresh],
    ['curator', curator],
    ['access', curator || has(s, 'reading', 'grant', 'held', 'vault', 'source_clearance')],
    ['chief', has(s, 'chief_of_staff')],
    ['when', tasksMade(s, null, null).filing || lint],
    ['check', true],
  ] as [StepName, boolean][]).filter(([, on]) => on).map(([name]) => name);
}

/** The agent that runs the vault's lint and is left as it is: one live, whose grant reads the vault (as
 *  loam.knowledge_setup._linter), else null. What the status can't say before a job names the vault (GET /lint/jobs). */
export function linterOf(jobs: LintJob[], vault: Pick<VaultTarget, 'id' | 'source_level'> | null, agents: Agent[]): number | null {
  const job = vault ? jobs.find((j) => j.vault_id === vault.id) : undefined;
  const agent = job && agents.find((a) => a.id === job.agent_id);
  return agent && vault && (agent.vault_grants ?? []).some((g) => g.vault_id === vault.id) && !aboveClearance(vault.source_level, agent.clearance)
    ? agent.id : null;
}

/** Which of the two repeating tasks the setup makes: the filing's when the curator has none; the lint's when the
 *  status says it's missing, or, before there's a job, unless another agent runs the vault's lint (`linter`, not the
 *  curator `curatorId`): that one is left as it is, its task its own. */
export const tasksMade = (s: Status, linter: number | null, curatorId: number | null) => ({
  filing: !s.agent || has(s, 'filing_task'),
  lint: s.job ? has(s, 'lint_task', 'lint_job') : linter === null || linter === curatorId,
});

/** What each step chose, for the body Set it up sends. */
export type Draft = {
  vaultId: number | null; folder: string; sources: JobSource[]; mode: 'new' | 'have'; haveId: number | null;
  agent: { name: string; description: string; soul_md: string; runtime: Runtime; model: string };
  clearance: SourceLevel; start: SourceLevel; chiefId: number | null; when: { filing: string; lintDay: Day; lint: string };
};

/** POST /reading/knowledge/setup's body: only what the steps shown asked. The job's live agent is always named
 *  (`agent_id`), so a change to it behind the page's back is `409 setup_changed`; a clearance only from What it may do,
 *  where it's said, so the code is never asked for a change you weren't shown; the shipped skill only for a curator the
 *  setup picks. */
export function bodyOf(s: Status, steps: StepName[], d: Draft, docId: string, reason: string) {
  const curator = s.agent ? { agent_id: s.agent.id } : d.mode === 'have' ? { agent_id: d.haveId }
    : { agent: { ...d.agent, name: d.agent.name.trim(), description: d.agent.description.trim(), model: d.agent.model.trim() } };
  return {
    ...(s.job && s.vault ? {} : { vault_id: d.vaultId }), folder: d.folder.trim() || 'knowledge/',
    sources: s.job ? [] : d.sources.map(({ vault_id, patterns }) => ({ vault_id, patterns })), ...curator,
    ...(steps.includes('access') && d.clearance !== d.start ? { clearance: d.clearance } : {}), skills: s.agent ? [] : ['curate-knowledge'],
    ...(steps.includes('chief') && d.chiefId !== null ? { chief_of_staff_id: d.chiefId } : {}),
    filing_at: d.when.filing, lint_day: d.when.lintDay, lint_at: d.when.lint, document_id: docId, reason,
  };
}

/** What the done screen names, from the setup as it stands after it: the filing, and the vault lint only when the
 *  curator runs it, each only when this setup was to make its task and it's there now (after a 404 the setup is read
 *  again, and may not be). */
export const madeAfter = (made: { filing: boolean; lint: boolean }, after: Status) => ({
  filing: made.filing && !has(after, 'filing_task'),
  lint: made.lint && !!after.agent && after.lint_job?.agent_id === after.agent.id && !has(after, 'lint_task', 'lint_job'),
});

/** The vault grants a job's agent needs, as loam.knowledge_setup._needed: write where your reading goes and where its
 *  notes are filed, read where it reads notes. */
export function needed(sources: JobSource[], vaultId: number | null): Map<number, VaultGrant['level']> {
  const need = new Map<number, VaultGrant['level']>(sources.map((x) => [x.vault_id, 'read']));
  for (const v of [...(vaultId === null ? [] : [vaultId]), ...sources.map((x) => x.target_vault_id)]) need.set(v, 'write');
  return need;
}

/** An agent's vault grants with what the job needs added: never lowered (loam.knowledge_setup._widened). */
export function widened(grants: VaultGrant[], need: Map<number, VaultGrant['level']>): VaultGrant[] {
  const have = new Map(grants.map((g) => [g.vault_id, g.level]));
  for (const [v, level] of need) if (have.get(v) !== 'write') have.set(v, level);
  return [...have].sort(([a], [b]) => a - b).map(([vault_id, level]) => ({ vault_id, level }));
}

/** Something the curator reads, at its level: the articles you add, the vault they go to, or a source vault's notes. */
export type Read = { what: string; level: SourceLevel; vaultId: number | null; source: boolean };

/** What would wait at this clearance: each thing it reads above it (a run reads none of it, so nothing from it is
 *  filed; the server says so too: `held`, `source_clearance`). Never raised on its own: the screen offers the raise. */
export const waiting = (reads: Read[], clearance: SourceLevel): Read[] => reads.filter((r) => aboveClearance(r.level, clearance));

/** The source vaults the screen may offer to leave out: only when the setup makes the job (an existing job keeps its
 *  sources, so those are Settings → Agents' to change). */
export const leavable = (s: Status, waits: Read[]): Read[] => (s.job ? [] : waits.filter((w) => w.source));

/** The clearance that reads all of them: the highest of their levels. */
export const raiseTo = (waits: Read[]): SourceLevel => SOURCE_LEVELS[Math.max(0, ...waits.map((w) => SOURCE_LEVELS.indexOf(w.level)))];

/** Patterns as typed, space-separated: `Daily/** Inputs/**`. */
export const patternsOf = (typed: string) => typed.split(/\s+/).filter(Boolean);

export const DAY_WORDS: Record<Day, string> = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' };

/** What the screen says once it's set up: when the filing first runs (tonight, or tomorrow once its time has passed,
 *  as the server starts it) and the lint's day, each only when this setup made its task. `now`: HH:MM in loam's zone. */
export function scheduled(made: { filing: boolean; lint: boolean }, at: { filing: string; lintDay: Day; lint: string }, now: string): string {
  const parts = [made.filing ? `Knowledge intake is scheduled: ${now < at.filing ? 'tonight' : 'tomorrow'} at ${at.filing}.` : 'Knowledge intake is set up.'];
  if (made.lint) parts.push(`The vault lint runs every ${DAY_WORDS[at.lintDay]} at ${at.lint}.`);
  return parts.join(' ');
}

/** HH:MM now in a timezone (loam's), for `scheduled`. */
export const clockIn = (zone: string, date = new Date()) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(date);

/** What changed between the status the screens were built on and the one a `409 setup_changed` answers, in words. */
export function changes(before: Status, now: Status): string[] {
  const out: string[] = [];
  if (before.agent?.id !== now.agent?.id) out.push(now.agent ? `Your reading is now filed by ${now.agent.name}.` : 'The agent that filed your reading is gone.');
  if (before.vault?.id !== now.vault?.id && now.vault) out.push(`Your reading now goes to ${now.vault.name}.`);
  const was = new Set(before.missing.map((i) => i.text));
  const is = new Set(now.missing.map((i) => i.text));
  out.push(...now.missing.filter((i) => !was.has(i.text)).map((i) => i.text));
  out.push(...before.missing.filter((i) => !is.has(i.text)).map((i) => `Done meanwhile: ${i.text}`));
  return out.length ? out : ['Your knowledge setup changed in Settings meanwhile.'];
}

// --- Make it intelligent (#93): the notes base kept in loam, set up in one press (MakeIntelligent.svelte) ---------------

export type Runs = { last_at: string | null; next_at: string | null };
export type Base = { id: number; name: string; folder: string; index: string; agents_md: boolean };
/** GET /reading/knowledge/setup?base_id=: the setup's status with the base's own. */
export type Intelligent = Status & { base: Base; reading_to: { id: number; name: string } | null; runs: Runs | null };

/** What only you can change, elsewhere, before the button can do anything: agents and what they run on are the flow's own
 *  steps before it, so they aren't among them. */
export const stoppers = (s: Status): Item[] => blockers(s).filter((i) => i.item !== 'runner' && i.item !== 'provider');

export type Choices = {
  chief: { id: number } | null; // your chief of staff, null with none
  reads: boolean; // it reads the base already
  soul: string; // a new curator's instructions
  when: { filing: string; lintDay: Day; lint: string };
  clearance: SourceLevel; // the curator's, as chosen under Change
  start: SourceLevel; // its own: a new one's, or the one it has
  move: boolean; // your articles filed in the base, where they go elsewhere now
};

/** The one body Make it intelligent sends: the base; your assistant made (no chief of staff) or let read it (named, so
 *  nothing changes unsaid); the job's curator named, or a new one, Curator, with loam's skill; the times; a clearance
 *  only when you raised it (the code is asked then); and the move of your articles, when you ticked it. */
export function intelligentBody(s: Intelligent, c: Choices) {
  return {
    base_id: s.base.id,
    ...(c.reads ? {} : { assistant: { vault_id: s.base.id, agent_id: c.chief?.id ?? null } }),
    ...(s.agent ? { agent_id: s.agent.id } : { agent: { name: 'Curator', description: 'Files your new notes and reading into your knowledge base', soul_md: c.soul }, skills: ['curate-knowledge'] }),
    filing_at: c.when.filing, lint_day: c.when.lintDay, lint_at: c.when.lint,
    ...(c.clearance !== c.start ? { clearance: c.clearance } : {}),
    ...(c.move ? { move_reading: true } : {}),
  };
}

/** The Notes page's line once the base is intelligent: when the curator last ran and when it runs next. */
export function runsLine(name: string, runs: Runs | null, now = Date.now()): string {
  const next = runs?.next_at ? exact(runs.next_at, undefined, now) : null;
  if (!runs?.last_at) return `${name} files your new notes. ${next ? `Its first run is ${next}.` : 'It has no run planned.'}`;
  return `${name} files your new notes. It last ran ${ago(runs.last_at, now)}${next ? `; next ${next}` : ''}.`;
}
