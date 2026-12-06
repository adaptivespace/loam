import { describe, expect, it } from 'vitest';
import type { Contact, MatchReview } from './contacts';
import type { Draft, GitHubAction } from './gateway.svelte';
import { counted, rowsOf, sourceTrouble, waitingLine, wants, type Lists } from './inbox';
import type { Integration } from './integrations.svelte';
import type { HookCall } from './hookcalls.svelte';
import { asks, hookOf, long } from './hookcalls.svelte';
import type { Held, Review as Question } from './needs.svelte';
import type { Refusal } from './refusals.svelte';
import type { Suggestion } from './suggestions.svelte';
import type { Entry } from './unplanned.svelte';

const entry = (id: number, at: string): Entry => ({
  id, source: 'github', key: String(id), title: `Entry ${id}`, link: null, tags: [], horizon: null, created_at: at, state: 'open', goal_id: null,
});
const review = (id: number, at: string): MatchReview => ({
  id, kind: 'match', name: 'Ana', email: null, company: null, text: 'Asked about the budget', day: '2026-11-20', tag: 'work',
  source: { kind: 'meeting', id: 'm1' }, link: null, author: 'curator', author_id: 4, created_at: at,
  candidates: [{ id: 'C1', name: 'Ana Novak' } as Contact], outcome: null, contact_id: null, note: null, settled_at: null,
});
const draft = (id: number, at: string, over: Partial<Draft> = {}): Draft => ({
  id, agent_id: 3, agent: 'Assistant', account_id: 1, account: 'assistant@', channel: 'email', to: ['sam@example.org'], subject: 'Re: Saturday',
  body: 'Saturday works.', has_html: false, in_reply_to: null, content_hash: 'x', reason: 'not on its allowlist', status: 'held', error: null,
  created_at: at, decided_at: null, github: null, ...over,
});
const question = (id: number, at: string): Question => ({
  id, kind: 'source', job: 'notes', agent: 'curator', vault_id: 1, path: 'Inbox/Meeting.md', reason: 'It could fit two vaults', at, document_id: null, title: null,
});
const held: Held = { kind: 'source', job: 'notes', agent: 'curator', agent_id: 4, vault_id: 2, name: 'Work', sources: 2, why: 'clearance', reading: false, reason: 'Work is private' };
const source = (id: number, at: string, over: Partial<Integration> = {}) => ({
  id, name: 'Work calendar', last_run_at: at, modified_at: at, last_error: null, conflicts: 0, attention: true, ...over,
}) as Integration;
const refusal = (key: string, at: string): Refusal => ({
  key, kind: 'note', code: 'level', at, agent_id: 4, agent: 'curator', run_id: null, what: 'change a note', where: 'Work', path: 'Plans.md', reason: 'No', repeats: 0,
});
const none: Lists = { drafts: [], calls: [], contacts: [], questions: [], holds: [], suggestions: [], sources: [], refusals: [], entries: [] };

describe('your Inbox as one list', () => {
  const lists: Lists = {
    ...none,
    entries: [entry(2, '2026-11-20T10:00:00.000Z'), entry(1, '2026-11-18T10:00:00.000Z')],
    contacts: [review(1, '2026-11-19T10:00:00.000Z'), review(2, '2026-11-21T10:00:00.000Z')],
    drafts: [draft(5, '2026-11-01T10:00:00.000Z')],
    questions: [question(7, '2026-11-22T10:00:00.000Z')],
    holds: [held],
    suggestions: [{ created_at: '2026-11-02T10:00:00.000Z' } as Suggestion, { created_at: '2026-11-03T10:00:00.000Z' } as Suggestion],
    sources: [source(9, '2026-11-23T10:00:00.000Z')],
    refusals: [refusal('v3', '2026-11-24T10:00:00.000Z')],
  };

  it('puts what to approve first, then what needs you, the problems and the work to plan, newest first within each', () => {
    expect(rowsOf(lists, 'all').map((r) => r.key)).toEqual(['a5', 'qsource7', 'c2', 'c1', 's', 'hsource:notes:2', 'rv3', 'p9', 'u2', 'u1']);
    expect(rowsOf(lists, 'needs').map((r) => r.key)).toEqual(['qsource7', 'c2', 'c1', 's', 'hsource:notes:2']);
    expect(rowsOf(lists, 'plan').map((r) => r.key)).toEqual(['u2', 'u1']);
    // The same moment: the higher id is the newer, as each list counts.
    expect(rowsOf({ ...none, entries: [entry(9, 'x'), entry(10, 'x')] }, 'all').map((r) => r.key)).toEqual(['u10', 'u9']);
  });

  it('lists a hook\'s call for an agent under Approve, by its time', () => {
    const call = { id: 3, hook: 'Zapier news', agent: 'clipper', created_at: '2026-11-25T10:00:00.000Z' } as HookCall;
    expect(rowsOf({ ...lists, calls: [call] }, 'approve').map((r) => r.key)).toEqual(['k3', 'a5']);
    expect(asks(call)).toBe('Zapier news wants clipper to act');
    expect(asks({ ...call, agent: null })).toBe('Zapier news wants a deleted agent to act');
    expect([long('x'.repeat(1200)), long('x'.repeat(1201)), long('\n'.repeat(12))]).toEqual([false, true, true]);
    expect(hookOf({ action: 'agent', agent_id: 4, instruction: 'Sum it up' })).toEqual(
      { agent_id: 4, instruction: 'Sum it up', level: 'restricted', runs_per_hour: 10, runs_per_day: 50 });
  });

  it('counts each kind and all, and says what waits in the order it shows', () => {
    const n = counted(lists);
    expect(n).toEqual({ all: 10, approve: 1, needs: 5, problem: 2, plan: 2 });
    expect(waitingLine(n)).toBe('1 to approve · 5 need you · 2 problems · 2 to plan');
    expect(waitingLine(counted({ ...none, contacts: [review(1, 'x')], sources: [source(1, 'x')] }))).toBe('1 needs you · 1 problem');
    expect(waitingLine(counted(none))).toBe('Nothing waits for you');
  });

  it('says in a sentence what an agent wants to send or post as you', () => {
    expect(wants(draft(1, 'x'))).toBe('Assistant wants to send an email to sam@example.org');
    expect(wants(draft(1, 'x', { channel: 'mattermost', to: ['@sam', '@ana'] }))).toBe('Assistant wants to send a message to @sam, @ana');
    expect(wants(draft(1, 'x', { to: ['sam@example.org\u200B', 'ana\u202E@example.org'] })))
      .toBe('Assistant wants to send an email to sam@example.org⟨U+200B⟩, ana⟨U+202E⟩@example.org'); // hidden characters as codes
    const github = { words: 'comment on an issue or a pull request', number: 7 } as GitHubAction;
    expect(wants(draft(1, 'x', { github, to: ['octo-owner/site#7'] }))).toBe('Assistant wants to comment on an issue or a pull request on octo-owner/site#7, as you');
    expect(wants(draft(1, 'x', { github: { ...github, words: 'open an issue', number: null }, to: ['octo-owner/site'] })))
      .toBe('Assistant wants to open an issue in octo-owner/site, as you');
  });

  it('says why a source needs a look, in its own words where it has them', () => {
    expect(sourceTrouble(source(1, 'x', { last_error: 'The password was refused' }))).toEqual({ title: 'Work calendar couldn’t sync', said: 'The password was refused' });
    expect(sourceTrouble(source(1, 'x', { conflicts: 2 })).title).toBe('Work calendar: 2 changes weren’t applied');
    expect(sourceTrouble(source(1, 'x')).title).toBe('Work calendar needs a look');
  });
});
