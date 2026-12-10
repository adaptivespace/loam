import { describe, expect, it } from 'vitest';
import { blockers, changes, clearanceFor, clockIn, needed, patternsOf, scheduled, stepsFor, tasksMade, widened, type Item, type Status } from './knowledgesetup';

const item = (key: string, fixable = true): Item => ({ item: key, text: `${key} is missing.`, fixable });
const status = (more: Partial<Status> = {}): Status => ({ agents_exist: true, complete: false, available: false, missing: [], job: null, agent: null, vault: null, ...more });
const job = { id: 1, name: 'daily', agent_id: 4, sources: [{ vault_id: 2, patterns: ['Daily/**'], target_vault_id: 2 }], reader_vault_id: 2 };
const set = status({ job, agent: { id: 4, name: 'curator' }, vault: { id: 2, name: 'Notes', lint_paths: ['knowledge/'] } });

describe('the steps', () => {
  it('asks everything when nothing is set up, the chief of staff only when none is picked', () => {
    expect(stepsFor(status({ missing: [item('job'), item('chief_of_staff')] }))).toEqual(['where', 'notes', 'curator', 'access', 'chief', 'when', 'check']);
    expect(stepsFor(status({ missing: [item('job')] }))).toEqual(['where', 'notes', 'curator', 'access', 'when', 'check']);
  });

  it('asks only what a partial setup misses', () => {
    expect(stepsFor({ ...set, missing: [item('reading'), item('filing_task')] })).toEqual(['access', 'when', 'check']);
    expect(stepsFor({ ...set, missing: [item('lint_paths')] })).toEqual(['where', 'check']);
    expect(stepsFor({ ...set, missing: [item('lint_job'), item('lint_task')] })).toEqual(['when', 'check']);
    expect(stepsFor({ ...set, missing: [item('held')] })).toEqual(['access', 'check']);
    // The job's agent was deleted: a curator, what it may do and its tasks, the vault and its notes kept.
    expect(stepsFor({ ...set, agent: null, missing: [item('agent')] })).toEqual(['curator', 'access', 'when', 'check']);
    expect(stepsFor({ ...set, vault: null, missing: [item('vault')] })).toEqual(['where', 'check']);
  });

  it('makes only the tasks that are missing', () => {
    expect(tasksMade({ ...set, missing: [item('filing_task')] })).toEqual({ filing: true, lint: false });
    expect(tasksMade({ ...set, missing: [item('lint_job')] })).toEqual({ filing: false, lint: true });
    expect(tasksMade(status({ missing: [item('job')] }))).toEqual({ filing: true, lint: true });
  });

  it('says what only Settings can fix', () => {
    expect(blockers({ ...set, missing: [item('paused', false), item('reading'), item('lint_ceiling', false)] }).map((i) => i.item)).toEqual(['paused', 'lint_ceiling']);
  });
});

describe('what the curator may do', () => {
  it('writes where your reading goes and is filed, reads where it only reads', () => {
    expect([...needed([{ vault_id: 3, patterns: ['Daily/**'], target_vault_id: 2 }], 2)]).toEqual([[3, 'read'], [2, 'write']]);
    expect([...needed([{ vault_id: 2, patterns: ['Daily/**'], target_vault_id: 2 }], 2)]).toEqual([[2, 'write']]);
  });

  it('widens grants to what is needed and never lowers one', () => {
    const need = new Map([[2, 'write'], [3, 'read']] as const);
    expect(widened([{ vault_id: 3, level: 'write' }, { vault_id: 1, level: 'read' }], need))
      .toEqual([{ vault_id: 1, level: 'read' }, { vault_id: 2, level: 'write' }, { vault_id: 3, level: 'write' }]);
  });

  it('keeps its clearance, a new one’s restricted, unless what it reads is higher', () => {
    expect(clearanceFor('restricted', ['standard', 'restricted'])).toBe('restricted');
    expect(clearanceFor('restricted', [])).toBe('restricted');
    expect(clearanceFor('standard', ['standard'])).toBe('standard');
    expect(clearanceFor('restricted', ['standard', 'private'])).toBe('private');
  });

  it('reads patterns as typed', () => expect(patternsOf('  Daily/**   Inputs/** ')).toEqual(['Daily/**', 'Inputs/**']));
});

describe('in words', () => {
  const at = { filing: '21:00', lintDay: 'sun' as const, lint: '20:00' };

  it('says when it first runs: tonight, or tomorrow once the time has passed', () => {
    expect(scheduled({ filing: true, lint: true }, at, '09:15')).toBe('Knowledge intake is scheduled: tonight at 21:00. The vault lint runs every Sunday at 20:00.');
    expect(scheduled({ filing: true, lint: false }, at, '21:30')).toBe('Knowledge intake is scheduled: tomorrow at 21:00.');
    expect(scheduled({ filing: false, lint: false }, at, '09:15')).toBe('Knowledge intake is set up.');
  });

  it('reads the clock in loam’s zone', () => {
    expect(clockIn('Europe/Zurich', new Date('2026-12-10T19:05:00Z'))).toBe('20:05');
  });

  it('says what changed meanwhile', () => {
    const now = { ...set, agent: { id: 9, name: 'filer' }, missing: [item('reading')] };
    expect(changes({ ...set, missing: [item('filing_task')] }, now))
      .toEqual(['Your reading is now filed by filer.', 'reading is missing.', 'Done meanwhile: filing_task is missing.']);
    expect(changes(set, set)).toEqual(['Your knowledge setup changed in Settings meanwhile.']);
  });
});
