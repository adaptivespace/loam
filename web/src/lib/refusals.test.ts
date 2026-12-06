import { describe, expect, it } from 'vitest';
import { outcome, tried, type Refusal } from './refusals.svelte';

const refusal = (key: string, over: Partial<Refusal> = {}): Refusal => ({
  key, kind: 'message', code: 'level', at: '2026-11-24T10:00:00.000Z', agent_id: 4, agent: 'Assistant', run_id: null, what: 'send a message',
  where: 'sam@example.org', path: null, reason: 'Assistant read Personal mail, a restricted account, so it can only send to you; not to sam@example.org', repeats: 0, ...over,
});

describe('writes refused for a level, in your Inbox', () => {
  it('says what the agent tried, and that nothing went out', () => {
    expect(tried(refusal('g1'))).toBe('Assistant tried to send a message to sam@example.org');
    expect(tried(refusal('g2', { kind: 'github', what: 'commit a file', where: 'octo-owner/site' }))).toBe('Assistant tried to commit a file on octo-owner/site, as you');
    expect(tried(refusal('v3', { kind: 'note', where: 'Work', path: 'Plans.md' }))).toBe('Assistant tried to change “Plans.md” in Work');
    expect(outcome(refusal('g1'))).toBe('Assistant read Personal mail, a restricted account, so it can only send to you; not to sam@example.org. Nothing was sent.');
    expect(outcome(refusal('v3', { kind: 'note', reason: 'Work is below what it read. Nothing was written' }))).toBe('Work is below what it read. Nothing was written.');
  });
});
