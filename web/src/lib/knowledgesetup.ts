// Add to knowledge's guided setup (KnowledgeSetup.svelte): which of its steps the server's status still asks for, the
// one body Set it up sends (POST /reading/knowledge/setup, loam.knowledge_setup), the curator's vault grants as the
// server widens them, and what each answer says in words. Nothing here decides anything: the server judges the setup
// again, all or nothing, and this mirrors it so each step can say first what it will do.
import { SOURCE_LEVELS, type SourceLevel, type VaultGrant } from './agents';
import type { Day } from './store.svelte';

export type Item = { item: string; text: string; fixable: boolean };
export type JobSource = { vault_id: number; patterns: string[]; target_vault_id: number };
export type Status = {
  agents_exist: boolean; complete: boolean; available: boolean; missing: Item[];
  job: { id: number; name: string; agent_id: number; sources: JobSource[]; reader_vault_id: number | null } | null;
  agent: { id: number; name: string } | null;
  vault: { id: number; name: string; lint_paths: string[] } | null;
  soul?: string; // GET only: the curator's soul loam ships
};

export type StepName = 'where' | 'notes' | 'curator' | 'access' | 'chief' | 'when' | 'check';

const has = (s: Status, ...keys: string[]) => s.missing.some((i) => keys.includes(i.item));

/** What the setup can't fix (a paused agent, a read-only vault, a task's ceiling): yours to change in Settings first,
 *  and while any is there, Set it up would change nothing (`409 setup_incomplete`). */
export const blockers = (s: Status): Item[] => s.missing.filter((i) => !i.fixable);

/** The steps still to do, in order: only those the status finds missing. Check and set up is always the last. */
export function stepsFor(s: Status): StepName[] {
  const fresh = !s.job; // no job: everything is chosen anew
  const curator = !s.agent; // no live curator: a new one, or one you have
  return ([
    ['where', fresh || has(s, 'vault', 'lint_paths')],
    ['notes', fresh],
    ['curator', curator],
    ['access', curator || has(s, 'reading', 'grant', 'held')],
    ['chief', has(s, 'chief_of_staff')],
    ['when', tasksMade(s).filing || tasksMade(s).lint],
    ['check', true],
  ] as [StepName, boolean][]).filter(([, on]) => on).map(([name]) => name);
}

/** Which of the two repeating tasks the setup makes: the filing's when it has none, the lint's when the curator runs
 *  the vault lint and has none (a lint another agent runs is left as it is). */
export const tasksMade = (s: Status) => ({
  filing: !s.agent || has(s, 'filing_task'),
  lint: !s.agent || has(s, 'lint_task', 'lint_job'),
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

/** The lowest clearance a curator may have to read all it's handed: its own (a new one's, restricted), or the
 *  highest level of what it reads when that's above it. */
export const clearanceFor = (start: SourceLevel, levels: SourceLevel[]): SourceLevel =>
  SOURCE_LEVELS[Math.max(...[start, ...levels].map((l) => SOURCE_LEVELS.indexOf(l)))];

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
