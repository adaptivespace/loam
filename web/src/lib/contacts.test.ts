import { describe, expect, it } from 'vitest';
import {
  anchorOf, byLetter, candidateLine, changesSince, changeTitle, contactsRedirect, contextSize, decisionsLine, DETAILS, lookAgain, mergeAddress, mergeTitle, mergeWhy, sideText, type MergePreview, nowText, createdBy, draftOf, givenLine, valueText, EMPTY as EMPTY_DRAFT, initials, jumpTarget, letterOf, question, saveable, since, sourceLabel, workLine, type Contact,
} from './contacts';

describe('contacts', () => {
  it('saves every field but one you changed to what the browser finds invalid; a stored one goes as it is', () => {
    const loaded = { ...EMPTY_DRAFT, name: 'Ana', email: 'ana', phone: '+41 44' }; // an agent's email the browser wouldn't take
    // The stored email untouched: sent as it is, nothing said, though the browser calls it invalid.
    expect(saveable({ ...loaded, role: 'CFO' }, loaded, { email: 'Include an @' })).toEqual({ data: { ...loaded, role: 'CFO' }, why: [] });
    // The phone changed to what the browser refuses: left out, by its label; the rest saves.
    const d = { ...loaded, phone: '+41 44 x', role: 'CFO' };
    const { data, why } = saveable(d, loaded, { email: 'Include an @', phone: 'Match the format' });
    expect(data).not.toHaveProperty('phone');
    expect(data).toMatchObject({ email: 'ana', role: 'CFO' });
    expect(why).toEqual(['Phone: Match the format']);
    expect(saveable(d, loaded, {})).toEqual({ data: d, why: [] }); // nothing invalid: all of it
  });
  it('gives a row the initials of the name’s first two words', () => {
    expect(['Ana Novak', 'Zoë', '  ćiro  ivić  ', 'Mary Ann Smith', '3M contact', '🦊 Fox', '', 'E\u0301mile Roux', '👩‍💻 Dev', '🇳🇱 Team']
      .map(initials)).toEqual(['AN', 'Z', 'ĆI', 'MA', '3C', '🦊F', '', 'ÉR', '👩‍💻D', '🇳🇱T']);
  });
  it('says how long since the last contact, roughly, as people do', () => {
    const t = '2026-10-22';
    expect([null, '2026-10-22', '2026-10-21', '2026-10-19', '2026-10-01', '2026-08-01', '2025-10-22', '2023-10-01'].map((d) => since(d, t))).toEqual([
      'no contact yet', 'today', 'yesterday', '3 days ago', '3 weeks ago', '3 months ago', '12 months ago', '3 years ago']);
    expect(since('2026-10-25', t)).toBe('2026-10-25'); // ahead of today: the day as it is
  });
  it('shows company and role together, or whichever there is', () => {
    expect([workLine({ company: 'Example AG', role: 'CFO' }), workLine({ company: null, role: 'CFO' }), workLine({ company: null, role: null })])
      .toEqual(['Example AG · CFO', 'CFO', '']);
  });
  it('turns a contact into form values, with empty strings for missing details', () => {
    const c = { name: 'Ana', email: null, phone: '+41', company: null, role: null, context_md: '', tags: ['work'] } as Contact;
    expect(draftOf(c)).toEqual({ name: 'Ana', email: '', phone: '+41', company: '', role: '', context_md: '', tags: ['work'] });
  });
});

describe('contacts from notes', () => {
  it('says who made a contact when an agent did', () => {
    expect([createdBy({ created_by: 'me', created_by_id: 0 }), createdBy({ created_by: 'curator', created_by_id: 4 })]).toEqual(['', 'created by curator']);
  });
  it('names a source by its note, or by its kind', () => {
    expect([sourceLabel({ kind: 'note', vault_id: 3, path: 'Daily/2026-10-29.md', sha: 'a' }), sourceLabel({ kind: 'meeting', id: 'x' }),
      sourceLabel({ kind: 'message', id: 7 }), sourceLabel({ kind: 'goal', id: 'g' })]).toEqual(['2026-10-29', 'a meeting', 'a message', 'a goal']);
  });
  it('tells a candidate from a namesake by its email, its work, and when you were last in touch', () => {
    const t = '2026-10-22';
    expect([candidateLine({ company: 'Example AG', role: 'CFO', email: 'a@x.org', last_contact: '2026-10-19' }, t),
      candidateLine({ company: null, role: null, email: 's.chen@example.net', last_contact: null }, t),
      candidateLine({ company: null, role: null, email: null, last_contact: null }, t)])
      .toEqual(['a@x.org, Example AG · CFO, last contact 3 days ago', 's.chen@example.net, no contact yet', 'no contact yet']);
  });
  it('says the email and company an agent gave beside a name, either alone', () => {
    expect([givenLine({ email: 'ana@example.org', company: 'Example AG' }), givenLine({ email: null, company: 'Example AG' }),
      givenLine({ email: null, company: null })]).toEqual(['ana@example.org · Example AG', 'Example AG', '']);
  });
  it('names a held change by its contact and fields, its values as text, and what changed since', () => {
    const c = (field: 'email' | 'company' | 'tags', before: string | string[] | null, now: string | string[] | null) =>
      ({ field, before, after: null, now });
    expect(changeTitle({ contact: { id: 'C1', name: 'Ana Novak' }, changes: [c('email', 'a', 'a')] })).toBe('Change Ana Novak’s email');
    expect(changeTitle({ contact: null, changes: [c('email', 'a', 'a'), c('company', 'b', 'b'), c('tags', [], [])] }))
      .toBe('Change a deleted contact’s email, company and tags');
    expect([valueText(null), valueText(''), valueText('Example AG'), valueText([]), valueText(['work', 'finance'])])
      .toEqual(['none', 'none', 'Example AG', 'none', '#work #finance']);
    expect([nowText({ field: 'company', now: 'Example SA' }), nowText({ field: 'tags', now: [] }), nowText({ field: 'context_md', now: 'x'.repeat(30_000) })])
      .toEqual(['company Example SA', 'tags none', 'the context is different']);
  });
  it('sends a moment’s old address on the Contacts page to its row in your Inbox, and nothing else', () => {
    expect(['#/contacts/review/12', '#/contacts/review/x', '#/contacts/01JQZ0V3K6Y8J2M4N5P6Q7R8S9', '#/contacts'].map(contactsRedirect))
      .toEqual(['#/inbox/review/12', null, null, null]);
  });
  it('files ð under D, as matching folds it', () => {
    expect(letterOf('Ðuro')).toBe('D');
  });
  it('asks about one candidate, several, or none left', () => {
    const c = (name: string) => ({ name }) as Contact;
    expect([question({ name: 'Ana N.', candidates: [c('Ana Novak')] }), question({ name: 'Ana', candidates: [c('Ana Novak'), c('Ana Petrović'), c('Ana Ruiz')] }),
      question({ name: 'Ana', candidates: [] })]).toEqual(['Is “Ana N.” Ana Novak?', 'Is “Ana” Ana Novak, Ana Petrović or Ana Ruiz?', 'Who is “Ana”?']);
  });
});

describe('the A–Z index', () => {
  it('files a name under its first letter without accents, anything else under #', () => {
    expect(['Ana', 'čedomir', ' Örs', 'émile', '42 Studio', '(Assistant)', '', 'Ñandu', 'Đorđe', 'Łukasz', 'Øystein', 'Æsa', 'Анна'].map(letterOf))
      .toEqual(['A', 'C', 'O', 'E', '#', '#', '#', 'N', 'D', 'L', 'O', 'A', '#']);
  });

  it('groups contacts A–Z by name, ignoring case and accents, with # last', () => {
    const names = ['zoë', 'Ana Petrović', 'ana Novak', 'Émile', '3M contact', 'Bea', 'Ćiro'];
    expect(byLetter(names.map((name) => ({ name }))).map((g) => [g.letter, g.contacts.map((c) => c.name)])).toEqual([
      ['A', ['ana Novak', 'Ana Petrović']], ['B', ['Bea']], ['C', ['Ćiro']], ['E', ['Émile']], ['Z', ['zoë']], ['#', ['3M contact']],
    ]);
  });

  it('jumps to the letter, or the next one with contacts, or the last before it', () => {
    const present = ['B', 'M', '#'];
    expect(['A', 'B', 'C', 'N', 'Z', '#'].map((l) => jumpTarget(l, present))).toEqual(['B', 'B', 'M', '#', '#', '#']);
    expect(jumpTarget('Q', ['B', 'M'])).toBe('M');
    expect(jumpTarget('A', [])).toBeNull();
  });

  it('comes back to the contact you opened, or near where it was if it went or moved', () => {
    const before = ['a', 'b', 'c', 'd', 'e'];
    expect(anchorOf(before, 'c', before)).toBe('c');
    expect(anchorOf(before, 'c', ['a', 'b', 'c', 'x', 'd', 'e'])).toBe('c'); // one added below it: still beside b
    expect(anchorOf(before, 'c', ['a', 'b', 'd', 'e'])).toBe('d'); // deleted: the one below
    expect(anchorOf(before, 'e', ['a', 'b', 'c', 'd'])).toBe('d'); // the last deleted: the one above
    expect(anchorOf(before, 'c', ['a', 'b', 'd', 'e', 'c'])).toBe('d'); // renamed to another letter
    expect(anchorOf(before, 'c', ['c', 'a', 'b', 'd', 'e'])).toBe('d'); // to the top of Recent
    expect(anchorOf(before, 'c', ['c', 'x'])).toBe('c'); // its neighbours all gone
    expect(anchorOf(['c'], 'c', ['x', 'c'])).toBe('c');
    expect(anchorOf(before, 'c', ['x'])).toBeNull();
    expect(anchorOf(before, 'y', ['a', 'y'])).toBe('y'); // not in the list then: only itself
    expect(anchorOf(before, 'y', ['a'])).toBeNull();
  });
});


describe('merging two contacts (ADR 0065)', () => {
  const sam = {
    id: 'S', name: 'Sam Lee', email: 'sam@example.net', phone: null, company: 'Example AG', role: null, context_md: 'Met at the offsite.',
    tags: ['work'], last_contact: null, entry_count: 1, sourced_count: 0, created_at: '2026-10-01T09:00:00.000Z',
    modified_at: '2026-10-02T09:00:00.000Z', created_by: 'me', created_by_id: 0, modified_by: 'me',
  } satisfies Contact;
  it('measures a joined context as the server does: bytes as UTF-8, characters as code points', () => {
    expect(contextSize('Prefers email.')).toEqual({ over: false, said: '14 of 30,000 bytes' });
    expect(contextSize('é'.repeat(15_000))).toEqual({ over: false, said: '30,000 of 30,000 bytes' });
    expect(contextSize('é'.repeat(15_001))).toEqual({ over: true, said: '30,002 bytes: at most 30,000. Shorten it to merge.' });
    expect(contextSize('x'.repeat(20_001)).over).toBe(true);
    expect(contextSize('🦊'.repeat(7_500))).toEqual({ over: false, said: '30,000 of 30,000 bytes' }); // 7,500 characters, not 15,000 UTF-16 units
  });
  it('says what changed since the view, by field, in words', () => {
    const now = { ...sam, role: 'Designer', context_md: 'Changed.', modified_at: '2026-10-03T09:00:00.000Z' };
    expect(changesSince([sam], [now])).toEqual(['Sam Lee’s role and context changed']);
    expect(changesSince([sam], [{ ...sam, modified_at: '2026-10-03T09:00:00.000Z' }])).toEqual(['Sam Lee changed']); // its history, say
    expect(changesSince([sam], [sam])).toEqual([]);
  });
  it('counts the decisions a merge touches in words', () => {
    expect(decisionsLine([{ kind: 'change' }, { kind: 'match' }, { kind: 'match' }])).toBe('1 held change and 2 matches');
    expect(decisionsLine([{ kind: 'merge' }])).toBe('1 suggested merge');
    expect(decisionsLine([])).toBe('');
  });
  it('offers an empty value as “none”, and every detail of the five', () => {
    expect([sideText(null), sideText(''), sideText('CFO')]).toEqual(['none', 'none', 'CFO']);
    expect(DETAILS).toEqual(['name', 'email', 'phone', 'company', 'role']);
  });
});

describe('looking again after a refused merge', () => {
  const side = (id: string, more: Partial<Contact> = {}): Contact => ({
    id, name: `Ana ${id}`, email: null, phone: null, company: 'Example AG', role: null, context_md: `About ${id}.`, tags: [], last_contact: null,
    entry_count: 0, sourced_count: 0, created_at: 'x', modified_at: 'x', created_by: 'me', created_by_id: 0, modified_by: 'me', ...more,
  });
  const preview = (a: Contact, b: Contact): MergePreview => ({
    contacts: [a, b], keep: a.id, fields: { name: b.id, email: b.id, phone: b.id, company: b.id, role: b.id }, context_md: `${a.context_md}\n\n${b.context_md}`,
    too_long: false, decisions: [],
  });
  const was = preview(side('A'), side('B'));
  const chose = { fields: { name: 'A', email: 'A', phone: 'A', company: 'A', role: 'A' }, context: 'Edited.' };
  it('keeps every choice when nothing you chose between changed', () => {
    const now = preview(side('A', { modified_at: 'y' }), side('B', { tags: ['new'] })); // changed, but not in a value you chose
    expect(lookAgain(was, chose, now)).toEqual({ ...chose, said: 'Looked again: your choices are as you left them.' });
  });
  it('resets a detail whose values changed, and the context when either changed, and says which', () => {
    const now = preview(side('A'), side('B', { role: 'Designer', context_md: 'Changed.' }));
    expect(lookAgain(was, chose, now)).toEqual({
      fields: { name: 'A', email: 'A', phone: 'A', company: 'A', role: 'B' }, context: now.context_md,
      said: 'Looked again: the role and context changed, so they’re back to loam’s default. The rest is as you left it.',
    });
    const one = preview(side('A', { email: 'ana@example.org' }), side('B'));
    expect(lookAgain(was, chose, one).said).toBe('Looked again: the email changed, so it’s back to loam’s default. The rest is as you left it.');
  });
});

describe('suggested merges in your Inbox (ADR 0065 §4)', () => {
  const who = (name: string, company: string | null = null) => ({ id: name, name, email: null, company, role: null, last_contact: null, created_by: 'me', created_by_id: 0 });
  it('asks whether two are one person, and says why: loam’s rule in words, or the agent’s reason as written', () => {
    expect(mergeTitle({ contacts: [who('Sam Lee'), who('Samantha Lee')] })).toBe('Same person? Sam Lee · Samantha Lee');
    expect(mergeTitle({ contacts: [who('Sam Lee'), null] })).toBe('Same person? Sam Lee · a deleted contact');
    expect(mergeWhy({ rule: 'email', reason: null, contacts: [who('A'), who('B')] })).toBe('Same email');
    expect(mergeWhy({ rule: 'name', reason: null, contacts: [who('A', 'Example AG'), who('B', 'example ag')] })).toBe('Close names at Example AG');
    expect(mergeWhy({ rule: null, reason: '<img src=x onerror=1> same phone', contacts: [] })).toBe('<img src=x onerror=1> same phone');
  });
  it('opens the merge view of the pair with the decision', () => {
    expect(mergeAddress({ id: 7, subject_id: 'A', other_id: 'B' })).toBe('#/contacts/A/merge/B/review/7');
  });
});
