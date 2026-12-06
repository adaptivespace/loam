import { describe, expect, it } from 'vitest';
import { definitionOf, formOf, NEW_AGENT, OWN_START, type GrantTarget, type VaultTarget } from './agents';
import { codeNeeded, flowClearance, intoForm, jobsOf, keptReach, NO_RIGHTS, otherChanges, rightsDiff, rightsOf, rightsSummary, shownRows, suggested, valueOf, widens, withJob,
  withValue, type Rights, type RightsData } from './rights';

const account = (more: Partial<GrantTarget>): GrantTarget =>
  ({ id: 1, name: 'Personal mail', type: 'yours', agent_id: null, ceiling: 'send', level: 'private', enabled: true, resources: [], ...more });
const vault = (more: Partial<VaultTarget>): VaultTarget =>
  ({ id: 5, name: 'Work', source_level: 'standard', level: 'write', health: 'ok', note_count: 3, ...more });
const data = (more: Partial<RightsData> = {}): RightsData => ({
  accounts: [account({})], vaults: [vault({})],
  github: { accounts: [{ id: 9, name: 'octo', login: 'octo-owner', enabled: true, reads: [] }],
    repos: [{ id: 21, name: 'octo-owner/site', account_id: 9, level: 'standard', archived: false }, { id: 22, name: 'octo-owner/old', account_id: 9, level: 'standard', archived: true }] },
  own: OWN_START, calendars: [], profileHeld: false, ...more,
});
const d = data();
const at = (r: Partial<Rights>): Rights => ({ ...NO_RIGHTS, ...r });

describe('a new agent’s narrow default', () => {
  it('reads only the goals you give it, and reports back on them, at the new agent’s clearance', () => {
    const made = definitionOf({ ...formOf(), name: 'x' });
    expect(made.scopes).toEqual(['assigned', 'write']);
    expect(rightsOf(made)).toEqual(NO_RIGHTS);
    expect(made.clearance).toBe(NEW_AGENT);
    const s = rightsSummary(NO_RIGHTS, d, null, 'Assistant');
    expect(s.see).toEqual(['the goals you give it, and those it’s mentioned on']);
    expect(s.send).toEqual(['only you']);
    expect(s.level).toBe('standard'); // the goals you give it are your share, at standard
  });
});

describe('jobs suggest the narrowest that does them', () => {
  it('a job ticked raises its rows to what it suggests; unticked, back to nothing', () => {
    const mail = withJob(NO_RIGHTS, [], 'mail', true, d, null);
    expect(mail.grants).toEqual([{ account_id: 1, level: 'read', resources: null }]);
    const github = withJob(mail, ['mail'], 'github', true, d, null);
    expect(github.github_grants).toEqual([{ account_id: 9, level: 'act', repos: [21] }]); // the repositories on now, not later ones or archived ones
    expect(withJob(github, ['mail', 'github'], 'mail', false, d, null).grants).toEqual([]);
    expect(withJob(NO_RIGHTS, [], 'notes', true, d, null).vault_grants).toEqual([{ vault_id: 5, level: 'read' }]); // read, never write, first
  });
  it('contacts come only with all your goals, as loam allows them, and go with them', () => {
    const contacts = withJob(NO_RIGHTS, [], 'contacts', true, d, null);
    expect(contacts.scopes).toEqual(['read', 'write', 'contacts']);
    expect(withValue(contacts, 'goals', 'own', d).scopes).toEqual(['assigned', 'write']);
  });
  it('step 2 shows your goals, what the jobs suggest and what it holds; a choice above the suggestion is wider', () => {
    const r = withValue(withJob(NO_RIGHTS, [], 'mail', true, d, null), 'account:1', 'send', d);
    expect(shownRows(r, ['mail'], d, null).map((x) => x.key)).toEqual(['goals', 'account:1']);
    expect(suggested(['mail'], d, null)).toEqual({ 'account:1': 'read' });
    expect(rightsDiff(NO_RIGHTS, r, d, null)).toEqual([{ what: 'Personal mail', from: 'Can’t see it', to: 'Can send to people on its list', wider: true }]);
    expect(jobsOf(r, d, null)).toEqual(['mail']);
    expect(jobsOf(at({ scopes: ['read', 'write'] }), d, null)).toEqual([]); // all your goals alone isn't looking after contacts
  });
});

describe('a job unticked puts its rows back to where the flow opened', () => {
  it('takes the job away, and leaves your goals as they were', () => {
    const assistant = at({ scopes: ['read', 'write', 'contacts'], clearance: 'private' });
    expect(withJob(assistant, ['contacts'], 'contacts', false, d, 3, assistant).scopes).toEqual(['read', 'write']); // all your goals stay
    const readOnly = at({ scopes: ['read', 'contacts'], clearance: 'private' });
    expect(withJob(readOnly, ['contacts'], 'contacts', false, d, 3, readOnly).scopes).toEqual(['read']); // it doesn't come to change goals
    const planner = at({ scopes: ['read', 'write', 'calendar'] });
    expect(withJob(planner, ['plan'], 'plan', false, d, 3, planner).scopes).toEqual(['read', 'write']);
  });
  it('a row the job raised goes back to what it was, not to nothing', () => {
    const saved = at({ grants: [{ account_id: 1, level: 'read', resources: null }] });
    const both = withJob(withJob(saved, [], 'mail', true, d, 3, saved), ['mail'], 'contacts', true, d, 3, saved);
    expect(withJob(both, ['contacts'], 'contacts', false, d, 3, saved)).toEqual(saved); // ticked and unticked: as it was
    const ticked = withJob(NO_RIGHTS, [], 'contacts', true, d, null);
    expect(withJob(ticked, ['contacts'], 'contacts', false, d, null).scopes).toEqual(['assigned', 'write']); // a new agent: back to its start
  });
  it('contacts unticked beside planning puts your goals back, not on all of them', () => {
    const planned = withJob(NO_RIGHTS, [], 'plan', true, d, null);
    const both = withJob(planned, ['plan'], 'contacts', true, d, null);
    expect(withJob(both, ['plan', 'contacts'], 'contacts', false, d, null).scopes).toEqual(['assigned', 'write']);
    expect(withJob(both, ['plan', 'contacts'], 'plan', false, d, null).scopes).toEqual(['read', 'write', 'contacts']); // contacts still needs all
    const writeOnly = at({ scopes: ['write'] }); // planning raised it to yours; contacts gone, it stays what planning asks
    const raised = withJob(withJob(writeOnly, [], 'plan', true, d, 3, writeOnly), ['plan'], 'contacts', true, d, 3, writeOnly);
    expect(withJob(raised, ['plan', 'contacts'], 'contacts', false, d, 3, writeOnly).scopes).toEqual(['assigned', 'write']);
  });
});

describe('what changes', () => {
  it('names what else Save sends, made on Profile or Access, in plain words, and never the rights', () => {
    const saved = definitionOf({ ...formOf(), name: 'Assistant' });
    const draft = definitionOf({ ...formOf(), name: 'Assistant', tools: ['webfetch'], maxSends: 3, skills: [4], reads: 'read', clearance: 'private' });
    expect(otherChanges(saved, draft)).toEqual(['the tools it may use', 'its skills', 'how many messages it may send an hour']);
    expect(otherChanges(saved, saved)).toEqual([]);
  });
  it('marks a wider choice wider and a narrower one narrower', () => {
    const before = at({ scopes: ['read', 'write'], vault_grants: [{ vault_id: 5, level: 'write' }] });
    const after = withValue(withValue(before, 'vault:5', 'read', d), 'reading', 'on', d);
    expect(rightsDiff(before, after, d, 3)).toEqual([
      { what: 'Your reading', from: 'Can’t see your reading', to: 'Can read your articles and highlights', wider: true },
      { what: 'Work (notes)', from: 'Can read and change them', to: 'Can read them', wider: false },
    ]);
    expect(rightsDiff(before, before, d, 3)).toEqual([]);
  });
  it('a raised clearance is a wider line of its own', () => {
    expect(rightsDiff(NO_RIGHTS, at({ clearance: 'private' }), d, null)).toEqual([{ what: 'The most private things it may read', from: 'Restricted', to: 'Private', wider: true }]);
  });
});

describe('wider is never missed', () => {
  it('your goals are two things, seeing and changing: a choice that gains either is wider', () => {
    expect(widens('goals', 'read', 'own')).toBe(true); // read only, then it changes the goals you give it
    expect(widens('goals', 'own', 'write')).toBe(true); // write only changes any goal (loam/goals.py check_write)
    expect(widens('goals', 'write', 'own')).toBe(true); // and sees none
    expect(widens('goals', 'all', 'own')).toBe(false);
    expect(rightsDiff(at({ scopes: ['read'] }), at({}), d, 3)).toEqual([
      { what: 'Your goals', from: 'All your goals, without changing them', to: 'Only the goals you give it', wider: true }]);
  });
  it('every change between two goals choices that gains seeing or changing any goal is wider (loam/goals.py visible, check_write)', () => {
    const scopes = { write: ['write'], own: ['assigned', 'write'], read: ['read'], all: ['read', 'write'] } as const;
    const wider: Record<string, string[]> = { write: ['own', 'read', 'all'], own: ['write', 'read', 'all'], read: ['write', 'own', 'all'], all: [] };
    for (const [from, a] of Object.entries(scopes)) for (const [to, b] of Object.entries(scopes)) {
      const line = rightsDiff(at({ scopes: [...a] }), at({ scopes: [...b] }), d, 3);
      expect([from, to, line.map((c) => c.wider)]).toEqual([from, to, from === to ? [] : [wider[from].includes(to)]]);
    }
    for (const key of ['calendar', 'reading', 'contacts', 'account:1', 'vault:5', 'github:9']) expect([key, widens(key, 'none', key.includes(':') ? 'read' : 'on')]).toEqual([key, true]);
  });
  it('a grant taken away and given back in the flow keeps what it was narrowed to', () => {
    const more = data({ accounts: [account({ resources: [{ id: 7, name: 'Inbox' }, { id: 8, name: 'Work' }] })],
      github: { ...d.github, repos: [...d.github.repos, { id: 23, name: 'octo-owner/new', account_id: 9, level: 'standard', archived: false }] } });
    const saved = at({ grants: [{ account_id: 1, level: 'read', resources: [7] }], github_grants: [{ account_id: 9, level: 'read', repos: [21] }] });
    const off = withJob(withJob(saved, ['mail', 'github'], 'mail', false, more, 3), ['github'], 'github', false, more, 3);
    const back = withJob(withJob(off, [], 'mail', true, more, 3), ['mail'], 'github', true, more, 3);
    expect([back.grants[0].resources, back.github_grants[0].repos]).toEqual([null, [21, 23]]); // what the choices alone give
    const kept = keptReach(back, saved);
    expect([kept.grants[0].resources, kept.github_grants[0].repos]).toEqual([[7], [21]]);
    expect(rightsDiff(saved, kept, more, 3)).toEqual([{ what: 'GitHub: octo', from: 'Can read issues and pull requests', to: 'Can read, and ask to post as you', wider: true }]);
  });
  it('a grant on more folders or repositories at the same level is wider (an Access tab change the flow saves)', () => {
    const more = data({ accounts: [account({ resources: [{ id: 7, name: 'Inbox' }] })] });
    const saved = at({ grants: [{ account_id: 1, level: 'read', resources: [7] }], github_grants: [{ account_id: 9, level: 'read', repos: [21] }] });
    const after = at({ grants: [{ account_id: 1, level: 'read', resources: null }], github_grants: [{ account_id: 9, level: 'read', repos: null }] });
    expect(rightsDiff(saved, after, more, 3)).toEqual([
      { what: 'Personal mail', from: 'Can read it (only Inbox)', to: 'Can read it (all of it)', wider: true },
      { what: 'GitHub: octo', from: 'Can read issues and pull requests (octo-owner/site)', to: 'Can read issues and pull requests (every repository)', wider: true },
    ]);
    expect(rightsDiff(after, saved, more, 3).map((c) => c.wider)).toEqual([false, false]);
  });
});

describe('the summary', () => {
  it('read only sees all your goals and changes none; write only changes them without seeing them', () => {
    const read = rightsSummary(at({ scopes: ['read', 'contacts'], clearance: 'private' }), d, 3, 'Assistant');
    expect([read.see, read.change, read.level]).toEqual([['all your goals and comments', 'your contacts'], [], 'private']); // contacts: no Write, no change
    const write = rightsSummary(at({ scopes: ['write'] }), d, 3, 'Assistant');
    expect([write.see, write.change, write.send]).toEqual([[], ['goals, without reading them back'], ['only you']]);
  });
  it('your profile, once there is one, goes to an agent cleared for it and puts it at its level', () => {
    const s = rightsSummary(NO_RIGHTS, data({ profileHeld: true }), null, 'Assistant');
    expect(s.see).toContain('what loam knows about you');
    expect(s.send).toEqual(['only you, because it reads restricted things']);
    expect(rightsSummary({ ...NO_RIGHTS, clearance: 'standard' }, data({ profileHeld: true }), null, 'Assistant').see).not.toContain('what loam knows about you');
  });
  it('a switched-off GitHub account still counts toward its level, and posts nothing', () => {
    const off = data({ github: { ...d.github, accounts: [{ ...d.github.accounts[0], enabled: false }] } });
    const s = rightsSummary(at({ github_grants: [{ account_id: 9, level: 'act', repos: null }] }), off, 3, 'Assistant');
    expect(s.notes.map((n) => n.kind)).toEqual(['off']);
    expect([s.send, s.ask]).toEqual([['only you'], []]);
  });
  it('a private read means it sends only to you, and says why in the level’s words', () => {
    const r = at({ grants: [{ account_id: 1, level: 'send', resources: null }], clearance: 'private' });
    const s = rightsSummary(r, d, 3, 'Assistant');
    expect(s.see).toContain('Personal mail');
    expect(s.send).toEqual(['only you, because it reads private things']);
    expect(s.ask).toEqual(['messages through Personal mail to anyone not on its list']);
    expect(s.notes[0]).toEqual({ kind: 'level', text: 'Assistant reads private things: Personal mail. Private: Only you. Only agents cleared for private read it, and whatever they make goes only to you or to places only you read.' });
    expect(s.terms).toContain('grants: Personal mail = send');
  });
  it('a standard agent with Send sends to the people on its list', () => {
    const s = rightsSummary(at({ grants: [{ account_id: 1, level: 'send', resources: null }] }), data({ accounts: [account({ level: 'standard' })] }), 3, 'Assistant');
    expect(s.send).toEqual(['you', 'people on its list, through Personal mail']);
  });
  it('explains a refused grant (above its clearance) and one switched off', () => {
    const r = at({ scopes: ['read', 'write', 'contacts'], grants: [{ account_id: 2, level: 'read', resources: null }] });
    const s = rightsSummary(r, data({ accounts: [account({ id: 2, name: 'Work mail', level: 'restricted', enabled: false })] }), 3, 'Assistant');
    expect(s.see).not.toContain('your contacts');
    expect(s.notes.map((n) => n.kind)).toEqual(['level', 'refused', 'off']);
    expect(s.notes[1].text).toBe('Refused: your contacts. They’re private, and Assistant may read up to restricted, so it reads nothing there.');
    expect(s.notes[2].text).toBe('Switched off: Work mail. Assistant may use it as soon as the account is switched on again.');
  });
  it('GitHub act asks first, and is limited where the agent reads more than the repository', () => {
    const r = at({ scopes: ['read', 'write'], github_grants: [{ account_id: 9, level: 'act', repos: null }] });
    const s = rightsSummary(r, d, 3, 'Assistant');
    expect(s.ask).toEqual(['each comment, label or review it posts on GitHub as you, unless you allowed that kind always']);
    expect(s.notes.map((n) => n.kind)).toEqual(['level', 'limited', 'limited']);
  });
});

describe('the 6-digit code, as the server asks for it', () => {
  it('only when the clearance changes: a new agent at any but its default, a saved one either way', () => {
    expect(codeNeeded(null, NEW_AGENT)).toBe(false);
    expect(codeNeeded(null, 'private')).toBe(true);
    expect(codeNeeded('restricted', 'restricted')).toBe(false);
    expect(codeNeeded('restricted', 'private')).toBe(true);
    expect(codeNeeded('private', 'restricted')).toBe(true);
  });
  it('the flow raises the clearance to what the rights read, and never lowers it', () => {
    const contacts = withJob(NO_RIGHTS, [], 'contacts', true, d, null);
    expect(flowClearance(NEW_AGENT, contacts, d, null)).toBe('private');
    expect(codeNeeded(null, flowClearance(NEW_AGENT, contacts, d, null))).toBe(true);
    const plan = withJob(NO_RIGHTS, [], 'plan', true, d, null);
    expect(codeNeeded(null, flowClearance(NEW_AGENT, plan, d, null))).toBe(false);
    expect(flowClearance('private', plan, d, null)).toBe('private');
  });
  it('writes back into the agent page’s draft', () => {
    const f = intoForm(formOf(), withJob(NO_RIGHTS, [], 'contacts', true, d, null));
    expect([f.reads, f.write, f.contacts]).toEqual(['read', true, true]);
    expect(valueOf(rightsOf(definitionOf(f)), 'contacts')).toBe('on');
  });
});
