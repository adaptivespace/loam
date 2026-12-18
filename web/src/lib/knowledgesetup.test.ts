import { describe, expect, it } from 'vitest';
import type { Agent } from './agents';
import { blockers, bodyOf, changes, clockIn, linterOf, madeAfter, needed, patternsOf, scheduled, stepsFor, tasksMade, widened,
  leavable, raiseTo, waiting, type Draft, type Item, type Read, type Status,
  intelligentBody, runsLine, type Intelligent } from './knowledgesetup';

const item = (key: string, fixable = true): Item => ({ item: key, text: `${key} is missing.`, fixable });
const status = (more: Partial<Status> = {}): Status => ({ agents_exist: true, complete: false, available: false, missing: [], job: null, agent: null, vault: null, lint_job: null, ...more });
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
    // A source vault above its clearance: its notes would wait, so What it may do offers the raise, or leaving it out.
    expect(stepsFor({ ...set, available: true, missing: [{ ...item('source_clearance'), vault_id: 3, level: 'private' }] })).toEqual(['access', 'check']);
    // The job's agent was deleted: a curator, what it may do and its tasks, the vault and its notes kept.
    expect(stepsFor({ ...set, agent: null, missing: [item('agent')] })).toEqual(['curator', 'access', 'when', 'check']);
    // Its vault gone, the curator live: the vault chosen anew is a write grant it gets, said in What it may do.
    expect(stepsFor({ ...set, vault: null, missing: [item('vault')] })).toEqual(['where', 'access', 'check']);
    // Nothing set up, and another agent runs the vault's lint: no lint to schedule, but the filing is.
    expect(stepsFor(status({ missing: [item('job')] }), false)).toEqual(['where', 'notes', 'curator', 'access', 'when', 'check']);
  });

  it('makes only the tasks that are missing', () => {
    expect(tasksMade({ ...set, missing: [item('filing_task')] }, null, 4)).toEqual({ filing: true, lint: false });
    expect(tasksMade({ ...set, missing: [item('lint_job')] }, null, 4)).toEqual({ filing: false, lint: true });
    expect(tasksMade(status({ missing: [item('job')] }), null, null)).toEqual({ filing: true, lint: true });
  });

  it('leaves a vault lint another agent runs as it is', () => {
    // Nothing set up: the lint job's live agent, not the curator, keeps it; the curator itself gets its task.
    expect(tasksMade(status({ missing: [item('job')] }), 7, null).lint).toBe(false);
    expect(tasksMade(status({ missing: [item('job')] }), 7, 9).lint).toBe(false);
    expect(tasksMade(status({ missing: [item('job')] }), 7, 7).lint).toBe(true);
    // The job's agent deleted, another agent's lint working: the status names no lint item, so none is made.
    expect(tasksMade({ ...set, agent: null, missing: [item('agent')] }, null, null)).toEqual({ filing: true, lint: false });
  });

  it('finds who runs the vault’s lint: a live agent whose grant reads the vault', () => {
    const vault = { id: 2, source_level: 'restricted' as const };
    const agent = (id: number, more: Partial<Agent> = {}) => ({ id, name: `a${id}`, clearance: 'restricted', vault_grants: [{ vault_id: 2, level: 'read' }], ...more }) as Agent;
    const jobs = [{ id: 1, vault_id: 2, agent_id: 7 }];
    expect(linterOf(jobs, vault, [agent(7)])).toBe(7);
    expect(linterOf(jobs, vault, [agent(8)])).toBeNull(); // deleted
    expect(linterOf(jobs, vault, [agent(7, { vault_grants: [] })])).toBeNull(); // no grant
    expect(linterOf(jobs, vault, [agent(7, { clearance: 'standard' })])).toBeNull(); // its grant reads nothing
    expect(linterOf(jobs, { id: 3, source_level: 'standard' }, [agent(7)])).toBeNull(); // another vault
    expect(linterOf(jobs, null, [agent(7)])).toBeNull();
  });

  it('names the lint when done only when the curator runs it', () => {
    const after = { ...set, lint_job: { id: 1, vault_id: 2, agent_id: 4 } };
    expect(madeAfter({ filing: true, lint: true }, after)).toEqual({ filing: true, lint: true });
    expect(madeAfter({ filing: true, lint: true }, { ...after, lint_job: { id: 1, vault_id: 2, agent_id: 7 } })).toEqual({ filing: true, lint: false });
    expect(madeAfter({ filing: true, lint: false }, after)).toEqual({ filing: true, lint: false });
    // Read again after a 404: a task still missing isn't said to be scheduled.
    expect(madeAfter({ filing: true, lint: true }, { ...after, missing: [item('filing_task'), item('lint_task')] })).toEqual({ filing: false, lint: false });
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

  it('says what would wait at its clearance, and the raise that reads it all', () => {
    const reads: Read[] = [{ what: 'the articles you add', level: 'restricted', vaultId: null, source: false },
      { what: 'notes in Notes', level: 'standard', vaultId: 2, source: false }, { what: 'notes from Personal', level: 'private', vaultId: 3, source: true }];
    expect(waiting(reads, 'restricted').map((r) => r.vaultId)).toEqual([3]);
    expect(waiting(reads, 'standard').map((r) => r.vaultId)).toEqual([null, 3]);
    expect(waiting(reads, 'private')).toEqual([]);
    expect(raiseTo(waiting(reads, 'restricted'))).toBe('private');
    // Left out only from a job the setup makes: an existing job keeps its sources.
    expect(leavable(status({ missing: [item('job')] }), waiting(reads, 'standard')).map((r) => r.vaultId)).toEqual([3]);
    expect(leavable(set, waiting(reads, 'standard'))).toEqual([]);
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
    expect(clockIn('America/New_York', new Date('2026-12-10T19:05:00Z'))).toBe('14:05');
  });

  it('says what changed meanwhile', () => {
    const now = { ...set, agent: { id: 9, name: 'filer' }, missing: [item('reading')] };
    expect(changes({ ...set, missing: [item('filing_task')] }, now))
      .toEqual(['Your reading is now filed by filer.', 'reading is missing.', 'Done meanwhile: filing_task is missing.']);
    expect(changes(set, set)).toEqual(['Your knowledge setup changed in Settings meanwhile.']);
  });
});

describe('the body Set it up sends', () => {
  const draft: Draft = { vaultId: 2, folder: ' knowledge/ ', sources: [{ vault_id: 2, patterns: ['Daily/**'], target_vault_id: 2 }], mode: 'new', haveId: null,
    agent: { name: ' Curator ', description: '', soul_md: 'soul', runtime: 'claude-code', model: '' }, clearance: 'restricted', start: 'restricted', chiefId: 5,
    when: { filing: '21:00', lintDay: 'sun', lint: '20:00' } };

  it('makes a new curator with the shipped skill when nothing is set up', () => {
    expect(bodyOf(status({ missing: [item('job')] }), ['where', 'notes', 'curator', 'access', 'when', 'check'], draft, 'doc', 'why')).toEqual({
      vault_id: 2, folder: 'knowledge/', sources: [{ vault_id: 2, patterns: ['Daily/**'] }],
      agent: { name: 'Curator', description: '', soul_md: 'soul', runtime: 'claude-code', model: '' }, skills: ['curate-knowledge'],
      filing_at: '21:00', lint_day: 'sun', lint_at: '20:00', document_id: 'doc', reason: 'why' });
    expect(bodyOf(status(), ['curator', 'check'], { ...draft, mode: 'have', haveId: 9 }, 'doc', '')).toMatchObject({ agent_id: 9, skills: ['curate-knowledge'] });
  });

  it('names the job’s live agent, and keeps its skills and vault as they are', () => {
    const body = bodyOf({ ...set, missing: [item('filing_task')] }, ['when', 'check'], draft, 'doc', '');
    expect(body).toMatchObject({ agent_id: 4, skills: [], sources: [] });
    expect(body).not.toHaveProperty('vault_id');
    expect(body).not.toHaveProperty('agent');
  });

  it('changes a clearance only from What it may do, where it was said', () => {
    const raised = { ...draft, clearance: 'private' as const };
    expect(bodyOf({ ...set, missing: [item('filing_task')] }, ['when', 'check'], raised, 'doc', '')).not.toHaveProperty('clearance');
    expect(bodyOf({ ...set, missing: [item('held')] }, ['access', 'check'], raised, 'doc', '')).toMatchObject({ clearance: 'private' });
    expect(bodyOf({ ...set, missing: [item('held')] }, ['access', 'check'], draft, 'doc', '')).not.toHaveProperty('clearance'); // unchanged
  });

  it('picks a chief of staff only when that step asked', () => {
    expect(bodyOf(status(), ['chief', 'check'], draft, 'doc', '')).toMatchObject({ chief_of_staff_id: 5 });
    expect(bodyOf(status(), ['check'], draft, 'doc', '')).not.toHaveProperty('chief_of_staff_id');
  });
});

describe('Make it intelligent (#93)', () => {
  const st = (agent: { id: number; name: string } | null) => ({ agents_exist: true, complete: false, available: false, missing: [], job: null, agent,
    vault: null, lint_job: null, base: { id: 4, name: 'Notes', folder: 'knowledge/', index: 'knowledge/index.md', agents_md: false },
    reading_to: null, runs: null }) as Intelligent;
  const when = { filing: '21:00', lintDay: 'sun' as const, lint: '20:00' };

  it('makes the assistant and a new curator, with no clearance and no move unless chosen', () => {
    expect(intelligentBody(st(null), { chief: null, reads: false, soul: 'S', when, clearance: 'restricted', start: 'restricted', move: false })).toEqual({
      base_id: 4, assistant: { vault_id: 4, agent_id: null },
      agent: { name: 'Curator', description: 'Files your new notes and reading into your knowledge base', soul_md: 'S' }, skills: ['curate-knowledge'],
      filing_at: '21:00', lint_day: 'sun', lint_at: '20:00' });
  });

  it('names your chief of staff and the curator you have, and leaves a chief that reads alone', () => {
    const named = intelligentBody(st({ id: 7, name: 'Filer' }), { chief: { id: 3 }, reads: false, soul: '', when, clearance: 'private', start: 'restricted', move: true });
    expect(named).toMatchObject({ assistant: { vault_id: 4, agent_id: 3 }, agent_id: 7, clearance: 'private', move_reading: true });
    expect('agent' in named || 'skills' in named).toBe(false);
    expect('assistant' in intelligentBody(st(null), { chief: { id: 3 }, reads: true, soul: '', when, clearance: 'restricted', start: 'restricted', move: false })).toBe(false);
  });

  it('says when the curator last ran and runs next', () => {
    const now = Date.parse('2026-12-18T12:00:00Z');
    expect(runsLine('Curator', { last_at: null, next_at: null }, now)).toBe('Curator files your new notes. It has no run planned.');
    expect(runsLine('Curator', { last_at: null, next_at: '2026-12-18T20:00:00Z' }, now)).toMatch(/^Curator files your new notes\. Its first run is .+, \d\d:00\.$/);
    expect(runsLine('Curator', { last_at: '2026-12-18T11:00:00Z', next_at: '2026-12-18T20:00:00Z' }, now)).toMatch(/It last ran 1h ago; next .+\.$/);
  });
});
