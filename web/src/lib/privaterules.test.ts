import { describe, expect, it } from 'vitest';
import { bodyOf, draftProblem, ruleText } from './privaterules';

describe('#private rules', () => {
  it('says each rule in words', () => {
    expect(ruleText({ kind: 'mail', source: 'Follow-up', integration: 'Home mail', keyword: null })).toBe('Mail in Home mail › Follow-up, and its copies in other folders');
    expect(ruleText({ kind: 'event', source: 'Work', integration: 'Personal', keyword: null })).toBe('Every event in Personal › Work');
    expect(ruleText({ kind: 'event', source: null, integration: null, keyword: 'zebra' })).toBe('Events with “zebra” in the title, in any calendar');
    expect(ruleText({ kind: 'event', source: 'Work', integration: 'Personal', keyword: 'zebra' })).toBe('Events with “zebra” in the title, in Personal › Work');
  });

  it('asks for what a rule needs, as the server does', () => {
    expect(draftProblem({ kind: 'mail', source_id: null, keyword: '' })).toBe('Pick a folder, label or channel');
    expect(draftProblem({ kind: 'event', source_id: null, keyword: '  ' })).toBe('Pick a calendar, type a keyword, or both');
    expect([draftProblem({ kind: 'event', source_id: 3, keyword: '' }), draftProblem({ kind: 'event', source_id: null, keyword: 'zebra' })]).toEqual([null, null]);
  });

  it('sends a keyword only for an event, trimmed', () => {
    expect(bodyOf({ kind: 'event', source_id: null, keyword: ' zebra ' })).toEqual({ kind: 'event', source_id: null, keyword: 'zebra' });
    expect(bodyOf({ kind: 'mail', source_id: 4, keyword: 'zebra' })).toEqual({ kind: 'mail', source_id: 4 });
  });
});
