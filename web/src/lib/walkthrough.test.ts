import { describe, expect, it } from 'vitest';
import { aboutYouOf, CHECKLIST, edits, inWalkthrough, known, left, nextStep, suggestedZone, withAboutYou, type Step } from './walkthrough';

const EMPTY = { name: '', address: '' };

describe('the walkthrough after the account', () => {
  it('opens at the first step neither done nor skipped, and not once each is one or the other', () => {
    expect(nextStep([{ step: 'about_you', state: null }, { step: 'first_goal', state: null }])).toBe('about_you');
    expect(nextStep([{ step: 'about_you', state: 'skipped' }, { step: 'first_goal', state: null }])).toBe('first_goal');
    expect(nextStep([{ step: 'about_you', state: 'done' }, { step: 'first_goal', state: 'skipped' }])).toBeNull();
  });

  it('never opens an item of the checklist only, at login or after a step, though it’s still to do', () => {
    const calendar: Step = { step: 'calendar', state: null, walkthrough: false };
    const steps: Step[] = [{ step: 'about_you', state: 'done', walkthrough: true }, { step: 'first_goal', state: null, walkthrough: true }, calendar];
    expect(nextStep(steps)).toBe('first_goal');
    expect(nextStep([steps[0], { ...steps[1], state: 'skipped' }, calendar])).toBeNull(); // a fresh install isn't sent into it
    expect(inWalkthrough(steps).map((s) => s.step)).toEqual(['about_you', 'first_goal']); // nor counted as a step of it
    expect(left([steps[0], { ...steps[1], state: 'done' }, calendar])).toEqual([calendar]); // the checklist lists it
  });

  it('lists every step not done as left, skipped or still to do, in order, each with its words', () => {
    const steps = [{ step: 'about_you', state: 'skipped' }, { step: 'first_goal', state: null }] as const;
    expect(left([...steps]).map((s) => s.step)).toEqual(['about_you', 'first_goal']);
    expect(left([{ step: 'about_you', state: 'done' }, { step: 'first_goal', state: 'skipped' }])).toEqual([{ step: 'first_goal', state: 'skipped' }]);
    expect(left([{ step: 'about_you', state: 'done' }, { step: 'first_goal', state: 'done' }])).toEqual([]);
    expect(Object.keys(CHECKLIST)).toEqual(['about_you', 'first_goal', 'calendar', 'mail', 'reader_inbox', 'notes', 'agents', 'backups']);
  });

  it('keeps an item waiting for you left, and says where it is finished', () => {
    // the Reader's mailbox, connected and not yet confirmed (the guard): left, with a way to the Reader’s settings
    expect(left([{ step: 'reader_inbox', state: 'waiting' }])).toEqual([{ step: 'reader_inbox', state: 'waiting' }]);
    expect(CHECKLIST.reader_inbox.waiting?.href).toBe('#/reader/settings');
    expect(Object.entries(CHECKLIST).filter(([, item]) => item.waiting).map(([step]) => step)).toEqual(['reader_inbox']);
  });

  it('doesn’t count an item that can’t be done here as left, and says why and where it’s set up', () => {
    // agents on an install without the agent runner (loam.agent_setup): shown, never nagged about
    const agents: Step = { step: 'agents', state: 'unavailable', walkthrough: false };
    expect(left([{ step: 'about_you', state: 'skipped' }, agents])).toEqual([{ step: 'about_you', state: 'skipped' }]);
    expect(left([agents])).toEqual([]); // nothing else left: All done
    expect(nextStep([{ step: 'about_you', state: 'done' }, agents])).toBeNull();
    expect(CHECKLIST.agents.unavailable?.section).toBe('agents-optional'); // docs/INSTALL.md's "Agents (optional)"
    expect(Object.entries(CHECKLIST).filter(([, item]) => item.unavailable).map(([step]) => step)).toEqual(['agents', 'backups']);
    expect(CHECKLIST.backups.unavailable?.section).toBe('backups-and-restore'); // with no backup folder: where install.sh sets one
    expect(left([{ ...agents, state: null }, { ...agents, state: 'skipped' }])).toHaveLength(2); // here, it's left as any
  });

  it('leaves out a step a newer loam added, which this page has no screen for', () => {
    const later = { step: 'a_later_step', state: null } as unknown as { step: 'about_you'; state: null };
    expect(known([{ step: 'about_you', state: 'done' }, later])).toEqual([{ step: 'about_you', state: 'done' }]);
  });

  it('writes your name and what to call you into an empty USER.md, and reads them back', () => {
    const body = withAboutYou('', edits({ name: ' Sam  Example ', address: 'Sam' }, EMPTY));
    expect(body).toBe('Name: Sam Example\n\nLikes to be called: Sam');
    expect(aboutYouOf(body)).toEqual({ name: 'Sam Example', address: 'Sam' });
    expect(aboutYouOf('')).toEqual(EMPTY);
  });

  it('writes only what you changed on the screen, so a field left as shown never overwrites USER.md as it is now', () => {
    // Another device saved a name after this screen showed none: saving only the zone here keeps it
    expect(edits(EMPTY, EMPTY)).toEqual({});
    expect(withAboutYou('Name: A', edits(EMPTY, EMPTY))).toBe('Name: A');
    expect(withAboutYou('Name: A', edits({ name: '', address: 'Al' }, EMPTY))).toBe('Name: A\n\nLikes to be called: Al');
    // Cleared on the screen: removed
    expect(edits({ name: '', address: '' }, { name: 'A', address: '' })).toEqual({ name: '' });
    expect(withAboutYou('Name: A\n\nLikes tea.', { name: '' })).toBe('Likes tea.');
  });

  it('replaces its own entries where they are and leaves every other one', () => {
    const before = 'Works as a teacher.\n\nName: Sam\n\nLikes tea, not coffee.\n';
    expect(withAboutYou(before, { name: 'Sam Example', address: 'Sam' }))
      .toBe('Works as a teacher.\n\nName: Sam Example\n\nLikes tea, not coffee.\n\nLikes to be called: Sam');
    expect(edits({ name: 'A\nB', address: '' }, EMPTY)).toEqual({ name: 'A B' });
  });

  it('reads and replaces only the first line of an entry the owner wrote more under', () => {
    const body = 'Name: Sam Example\nPronouns: they/them\nLives by the sea.';
    expect(aboutYouOf(body).name).toBe('Sam Example');
    expect(withAboutYou(body, { name: 'Sam Other' })).toBe('Name: Sam Other\nPronouns: they/them\nLives by the sea.');
    expect(withAboutYou(body, { name: '' })).toBe('Pronouns: they/them\nLives by the sea.');
    expect(withAboutYou('Name: Sam\n    - likes tea\n\nWorks nights.', { name: '' })).toBe('- likes tea\n\nWorks nights.');
  });

  it('suggests the zone loam has once it isn’t the default, else this browser’s', () => {
    expect(suggestedZone('UTC', 'Europe/Berlin')).toBe('Europe/Berlin');
    expect(suggestedZone('Asia/Tokyo', 'Europe/Berlin')).toBe('Asia/Tokyo');
    expect(suggestedZone('UTC', '')).toBe('UTC');
  });
});
