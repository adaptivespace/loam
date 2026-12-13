import { describe, expect, it } from 'vitest';
import { aboveClearance, access, clearanceNeeds, clearanceProblem, NEW_AGENT, OWN_START, atLevel, consequence, grantText, withGrant, withResource, restrictedBy, capabilities, costLimitNote, definitionOf, exportBlock, lineDiff, versionChanges, type Version, gatewayLine, TRIGGERS, memoryKey, memoryLine, toolsLine, withPage, type Memory, transcriptLines, bySession, inUserMd, dirtyTabs, formOf, formProblem, grantLevel, isOpenAIModel, modelFor, modelOptions, modelsPath, pickRunsOn, runsOn, codexProblem, onChatGPT, runtimeOptions, type Runtime, pickupLabel, privateAccounts, privateSources, pullAssignee, restriction, runsToday, type Definition, type GrantTarget, type Scope, privateVaults, withVaultGrant, writeRefused, type VaultTarget, skillsLine, skillsNote, type SkillTarget, githubReach, privateRepos, withGitHubGrant, withRepo, type GitHubRepo, actNote, definitionLevel, profileNeed, readingNote, readsAbove, readsAt, underCeiling, ceilingNote, privateGoalsNote } from './agents';
import { splitTime } from './format';

const [assistant, briefing, health] = [{ id: 3, name: 'assistant' }, { id: 4, name: 'Briefing' }, { id: 7, name: 'net-health' }];
const names = [assistant, briefing, health];

describe('@name in capture', () => {
  it('takes a known agent out of the title, anywhere, in the agent’s own spelling', () => {
    expect(pullAssignee('Draft Q4 review @assistant', names)).toEqual({ title: 'Draft Q4 review', assignee: assistant });
    expect(pullAssignee('@BRIEFING send the summary', names)).toEqual({ title: 'send the summary', assignee: briefing });
    expect(pullAssignee('Check @net-health logs', names)).toEqual({ title: 'Check logs', assignee: health });
  });
  it('leaves a time to splitTime: "Draft Q4 review @assistant 9:30" is assistant’s, at 09:30', () => {
    const { title, assignee } = pullAssignee('Draft Q4 review @assistant 9:30', names);
    expect(assignee).toBe(assistant);
    expect(splitTime(title)).toEqual({ title: 'Draft Q4 review', start_time: '09:30', end_time: null });
    expect(pullAssignee('Standup @9:30', names)).toEqual({ title: 'Standup @9:30', assignee: null });
  });
  it('keeps email addresses, unknown names and longer words in the title', () => {
    expect(pullAssignee('Mail owner@example.com', names)).toEqual({ title: 'Mail owner@example.com', assignee: null });
    expect(pullAssignee('Write to a@assistant.ch', names)).toEqual({ title: 'Write to a@assistant.ch', assignee: null });
    expect(pullAssignee('Ask @nobody', names)).toEqual({ title: 'Ask @nobody', assignee: null });
    expect(pullAssignee('Ask @assistants', names)).toEqual({ title: 'Ask @assistants', assignee: null });
  });
  it('the first of two matches wins; the other stays in the title', () => {
    expect(pullAssignee('Prep @nobody @briefing then @assistant', names)).toEqual({ title: 'Prep @nobody then @assistant', assignee: briefing });
  });
  it('a title that is only the name stays as typed', () => {
    expect(pullAssignee('@assistant', names)).toEqual({ title: '@assistant', assignee: null });
    expect(pullAssignee('Nothing to see', [])).toEqual({ title: 'Nothing to see', assignee: null });
  });
});

describe('the daily run cap', () => {
  it('counts runs today against the cap', () => {
    expect(runsToday(0, 20)).toEqual({ label: '0 of 20 runs today', capped: false });
    expect(runsToday(19, 20)).toEqual({ label: '19 of 20 runs today', capped: false });
    expect(runsToday(20, 20)).toEqual({ label: '20 of 20 runs today', capped: true });
    expect(runsToday(1, 1)).toEqual({ label: '1 of 1 run today', capped: true });
  });
});

describe('the pick-up time on the assignee badge', () => {
  const now = '2026-10-20 10:00'; // Tue 20 Oct, in loam's timezone
  const goal = (period_start: string, start_time: string | null, horizon: 'day' | 'week' = 'day', recurring = false) =>
    ({ horizon, period_start, start_time, recurring });
  it('shows the time of a timed goal still to come, with its date when that isn’t today', () => {
    expect(pickupLabel(goal('2026-10-20', '14:00'), now)).toBe('14:00');
    expect(pickupLabel(goal('2026-10-21', '14:00'), now)).toBe('Wed 21 Oct, 14:00');
  });
  it('shows nothing once it has arrived, or for a goal that arrives at once', () => {
    expect(pickupLabel(goal('2026-10-20', '10:00'), now)).toBe('');
    expect(pickupLabel(goal('2026-10-19', '14:00'), now)).toBe('');
    expect(pickupLabel(goal('2026-10-20', null), now)).toBe('');
    expect(pickupLabel(goal('2026-10-19', null, 'week'), now)).toBe('');
    expect(pickupLabel({ horizon: null, period_start: null, start_time: null }, now)).toBe('');
  });
  it('shows an untimed goal’s period until it starts: never before its time, a date being a time too', () => {
    expect(pickupLabel(goal('2026-10-21', null), now)).toBe('21 Oct');
    expect(pickupLabel(goal('2026-10-26', null, 'week'), now)).toBe('W44');
  });
  it('shows an untimed occurrence’s period until it starts', () => {
    expect(pickupLabel(goal('2026-10-21', null, 'day', true), now)).toBe('21 Oct');
    expect(pickupLabel(goal('2026-10-26', null, 'week', true), now)).toBe('W44');
    expect(pickupLabel(goal('2026-10-20', null, 'day', true), now)).toBe('');
    expect(pickupLabel(goal('2026-10-22', '09:00', 'day', true), now)).toBe('Thu 22 Oct, 09:00');
  });
});

describe('the Model list of an OpenCode agent', () => {
  const offered = ['gpt-6.1-sol', 'gpt-6-luna'];
  it('lists what the account offers, its default first and marked', () => {
    expect(modelOptions(offered, 'gpt-6-luna')).toEqual([
      { value: 'gpt-6.1-sol', label: 'gpt-6.1-sol (default)' }, { value: 'gpt-6-luna', label: 'gpt-6-luna' }]);
  });
  it('keeps a saved model the account no longer offers, marked, and a saved openai/ prefix as saved', () => {
    expect(modelOptions(offered, 'gpt-5.5').at(-1)).toEqual({ value: 'gpt-5.5', label: "gpt-5.5 (can't run now)" });
    expect(modelOptions(offered, 'openai/gpt-6-luna')).toEqual([
      { value: 'gpt-6.1-sol', label: 'gpt-6.1-sol (default)' }, { value: 'openai/gpt-6-luna', label: 'gpt-6-luna' }]);
    expect(modelOptions(offered, '')).toHaveLength(2);
  });
  it('picks the first the runtime can run, as runner-check.sh does, unless the model is listed or saved on this runtime', () => {
    expect(modelFor(offered, '', 'opencode', null)).toBe('gpt-6.1-sol'); // new
    expect(modelFor(offered, 'claude-opus-5-5', 'opencode', null)).toBe('gpt-6.1-sol'); // left from Claude Code
    expect(modelFor(offered, 'gpt-6.1-terra', 'opencode', null)).toBe('gpt-6.1-sol'); // Codex's, which OpenCode can't run
    expect(modelFor(offered, 'gpt-6.1-terra', 'opencode', { runtime: 'codex', model: 'gpt-6.1-terra' })).toBe('gpt-6.1-sol');
    expect(modelFor(offered, 'gpt-6.1-terra', 'opencode', { runtime: 'opencode', model: 'gpt-6.1-terra' })).toBe('gpt-6.1-terra'); // saved: shown, not swapped
    expect(modelFor(offered, 'openai/gpt-6-luna', 'opencode', null)).toBe('openai/gpt-6-luna');
  });
  it('marks no default in a list that has none, as an API key’s', () => {
    expect(modelOptions(['claude-opus-5-5', 'claude-haiku-4-5'], 'claude-haiku-4-5', '')[0]).toEqual({ value: 'claude-opus-5-5', label: 'claude-opus-5-5' });
    // OpenRouter names OpenAI's models openai/<id> itself: one saved so is its own, not ChatGPT's <id>
    const routed = ['anthropic/claude-haiku-4.5', 'openai/gpt-6.3-astra'];
    expect(modelOptions(routed, 'openai/gpt-6.3-astra', '')).toEqual(routed.map((m) => ({ value: m, label: m })));
    expect(modelFor(routed, 'openai/gpt-6.3-astra', 'opencode', null)).toBe('openai/gpt-6.3-astra');
  });
  it('tells an OpenAI model from a Claude one, as loam does', () => {
    expect([isOpenAIModel('gpt-6.1-sol'), isOpenAIModel('openai/o3'), isOpenAIModel('claude-opus-5-5'), isOpenAIModel('')]).toEqual([true, true, false, false]);
  });
});

describe('Runs on', () => {
  it('is the agent’s provider, or its runtime’s subscription', () => {
    expect([runsOn({ provider: '', runtime: 'claude-code' }), runsOn({ provider: '', runtime: 'codex' }), runsOn({ provider: 'anthropic', runtime: 'claude-code' }),
      runsOn({ runtime: 'opencode' }), runsOn({ provider: 'openrouter', runtime: 'opencode' })]).toEqual(['claude', 'chatgpt', 'anthropic', 'chatgpt', 'openrouter']); // a version from before agent.provider
  });
  it('picks what the agent saves, keeping a runtime the provider runs', () => {
    expect(pickRunsOn('anthropic', 'opencode')).toEqual({ provider: 'anthropic', runtime: 'claude-code' });
    expect(pickRunsOn('claude', 'claude-code')).toEqual({ provider: '', runtime: 'claude-code' });
    expect(pickRunsOn('chatgpt', 'claude-code')).toEqual({ provider: '', runtime: 'opencode' });
    expect(pickRunsOn('chatgpt', 'codex')).toEqual({ provider: '', runtime: 'codex' });
    expect(pickRunsOn('openrouter', 'codex')).toEqual({ provider: 'openrouter', runtime: 'opencode' }); // OpenCode alone runs on OpenRouter
  });
  it('asks its provider for the Model list, ChatGPT’s for its runtime, and none for Claude’s subscription', () => {
    expect(modelsPath({ provider: 'anthropic', runtime: 'claude-code' })).toBe('/providers/anthropic/models');
    expect(modelsPath({ provider: 'openrouter', runtime: 'opencode' })).toBe('/providers/openrouter/models');
    expect(modelsPath({ provider: '', runtime: 'codex' })).toBe('/providers/chatgpt/models?runtime=codex');
    expect(modelsPath({ provider: '', runtime: 'claude-code' })).toBeNull();
  });
});

describe('data flow', () => {
  it('reading all goals or contacts restricts an agent; its assigned goals don’t', () => {
    expect(privateSources(['read', 'write'])).toEqual(['all goals']);
    expect(privateSources(['read', 'contacts'])).toEqual(['all goals', 'contacts']);
    expect(privateSources(['assigned', 'write'])).toEqual([]);
    expect(privateSources(['write', 'calendar'])).toEqual([]);
    expect(privateSources(['write', 'reading'])).toEqual(['your reading library']); // newsletters are mail
  });
  it('says what that means before you save', () => {
    expect(restriction('Briefing', ['read'])).toBe('Briefing reads all goals. A run that has read any of it sends only to you, on every channel,'
      + ' and assigns goals to, mentions and replies to only agents cleared for what it read; so does Briefing’s own token outside a run.');
    expect(restriction('Assistant', ['write'], [{ name: 'owner@private', level: 'restricted' }]))
      .toMatch(/^Assistant reads owner@private, a restricted account\. A run that has read any of it sends only to you, on every channel,/);
    expect(restriction('Assistant', ['write'], [{ name: 'owner@private', level: 'private' }])).toMatch(/^Assistant reads owner@private, a private account\. /);
    expect(restriction(' ', ['read', 'contacts'])).toMatch(/^This agent reads all goals and contacts\. A run .* so does its own token outside a run\.$/);
    expect(restriction('assistant', ['assigned', 'write'])).toBe('');
  });
  it('names the access in the agent list', () => {
    expect(access(['read', 'write'])).toBe('Read and write');
    expect(access(['assigned', 'write', 'calendar'])).toBe('Read assigned goals and write · calendar');
    expect(access(['write'])).toBe('Write only');
    expect(access(['write', 'reading'])).toBe('Write only · reading');
  });
});

const saved: Definition = {
  name: 'assistant', description: 'Plans my week', soul_md: 'You are Assistant.', runtime: 'claude-code', provider: '', model: '', scopes: ['read', 'write'],
  builtin_tools: ['bash', 'read'], max_runs_per_day: 20, grants: [{ account_id: 1, level: 'send', resources: null }], max_sends_per_hour: 10, max_cost_usd: 0, keep_transcripts: false,
  vault_grants: [{ vault_id: 7, level: 'write' }], max_chats_per_day: 40, skills: [2, 5], github_grants: [{ account_id: 9, level: 'read', repos: [31] }],
  keep_memories: true, clearance: 'restricted',
};
const acct = (id: number, name: string, more: Partial<GrantTarget> = {}): GrantTarget =>
  ({ id, name, type: 'shared', agent_id: null, ceiling: 'send', level: 'standard', enabled: true, resources: [], ...more });

describe('the agent page’s draft', () => {
  it('round-trips a saved agent unchanged, so nothing is dirty', () => {
    expect(definitionOf(formOf(saved))).toEqual(saved);
    expect(dirtyTabs(formOf(saved), saved)).toEqual([]);
  });
  it('saves skills sorted, each once, with the Access tab', () => {
    expect(definitionOf({ ...formOf(saved), skills: [5, 2, 5] }).skills).toEqual([2, 5]);
    expect(dirtyTabs({ ...formOf(saved), skills: [2] }, saved)).toEqual(['access']);
    expect(formOf({ ...saved, skills: undefined as unknown as number[] }).skills).toEqual([]);  // an agent from before skills
  });
  it('counts the chat cap with the Access tab', () => {
    expect(dirtyTabs({ ...formOf(saved), maxChats: 41 }, saved)).toEqual(['access']);
    expect(formOf().maxChats).toBe(100);
  });
  it('drops Calendar events without Write and Contacts without Read all goals', () => {
    const f = { ...formOf(saved), reads: 'assigned' as const, write: false, calendar: true, contacts: true };
    expect(definitionOf(f).scopes).toEqual(['assigned']);
  });
  it('keeps Reading with Read or Write, in loam’s order, and drops it with neither', () => {
    expect(definitionOf({ ...formOf(saved), reading: true }).scopes).toEqual(['read', 'write', 'reading']);
    expect(definitionOf({ ...formOf(saved), reads: '', reading: true }).scopes).toEqual(['write', 'reading']);
    expect(definitionOf({ ...formOf(saved), reads: '', write: false, reading: true }).scopes).toEqual([]);
    expect(formOf({ ...saved, scopes: ['write', 'reading'] }).reading).toBe(true);
  });
  it('marks each tab that has an edit, and only those', () => {
    expect(dirtyTabs({ ...formOf(saved), name: 'Assistant' }, saved)).toEqual(['profile']);
    expect(dirtyTabs({ ...formOf(saved), tools: ['read'] }, saved)).toEqual(['access']);
    expect(dirtyTabs({ ...formOf(saved), maxRuns: 5, maxSends: 3 }, saved)).toEqual(['access']);
    expect(dirtyTabs({ ...formOf(saved), name: 'Assistant', keep: true }, saved)).toEqual(['profile', 'access']);
    expect(dirtyTabs({ ...formOf(saved), tools: ['read', 'bash'] }, saved)).toEqual([]); // the same once saved
  });
  it('saves no cost limit as 0, and says which runtime enforces one', () => {
    expect(definitionOf({ ...formOf(saved), maxCost: null as unknown as number }).max_cost_usd).toBe(0); // an emptied field
    expect(dirtyTabs({ ...formOf(saved), maxCost: 0.5 }, saved)).toEqual(['access']);
    expect(costLimitNote('claude-code', 0.5)).toMatch(/^Claude Code stops a run once its API-equivalent cost reaches \$0\.5;/);
    expect(costLimitNote('opencode', 0.5)).toMatch(/^Not enforced for OpenCode/);
    expect(costLimitNote('codex', 0.5)).toMatch(/^Not enforced for Codex/);
    expect(costLimitNote('opencode', 0, 'openrouter')).toBe('Cost per run isn’t enforced on OpenRouter: the key’s credit limit is your cap.');
  });
  it('offers Codex only when the runner has it, or the agent runs on it', () => {
    const names = (built: string[] | null, current: Runtime | null) => runtimeOptions(built, current).map(([r]) => r);
    expect(names(['claude-code', 'codex', 'opencode'], null)).toEqual(['claude-code', 'opencode', 'codex']);
    expect(names(['claude-code', 'opencode'], 'opencode')).toEqual(['claude-code', 'opencode']);
    expect(names(null, null)).toEqual(['claude-code', 'opencode']); // loam doesn't know: not offered
    expect(names(['claude-code'], 'codex')).toEqual(['claude-code', 'opencode', 'codex']); // a saved one stays
    expect(onChatGPT('codex') && onChatGPT('opencode') && !onChatGPT('claude-code')).toBe(true);
  });
  it('refuses for Codex the tools it could only give by widening them, as loam does', () => {
    const codex = { ...formOf(saved), runtime: 'codex' as Runtime, model: 'gpt-6-luna', skills: [] as number[] };
    expect(formProblem({ ...codex, tools: [] })).toBe('');
    expect(formProblem({ ...codex, tools: ['read', 'bash'] })).toBe('');
    expect(formProblem({ ...codex, tools: ['edit', 'write'] })).toBe('');
    expect(formProblem({ ...codex, tools: ['read'] })).toMatch(/^Codex reads, finds and searches files only with its shell/);
    expect(formProblem({ ...codex, tools: ['bash', 'webfetch'] })).toMatch(/^Codex has no web fetch tool/);
    expect(formProblem({ ...codex, tools: [], skills: [3] })).toMatch(/^Codex opens a skill’s SKILL.md with its shell/);
    expect(codexProblem(['grep'], false)).toMatch(/tick Shell too/);
    expect(formProblem({ ...codex, tools: ['edit'] })).toMatch(/^Codex edits and writes files with one tool/);
    expect(formProblem({ ...codex, tools: ['write', 'bash'] })).toMatch(/^Codex edits and writes files with one tool/);
    expect(formProblem({ ...formOf(saved), runtime: 'opencode', model: 'gpt-6-luna', tools: ['read'] })).toBe(''); // OpenCode has a read tool
  });
  it('says why it can’t be saved', () => {
    expect(formProblem(formOf(saved))).toBe('');
    expect(formProblem({ ...formOf(saved), name: ' ' })).toMatch(/needs a name/);
    expect(formProblem({ ...formOf(saved), reads: 'assigned', write: false })).toMatch(/needs Write/);
    expect(formProblem({ ...formOf(saved), reads: '', write: false })).toMatch(/Read all goals or Write/);
    expect(formProblem(formOf())).toMatch(/needs a name/); // a new agent
  });
});

describe('grants as loam judges them', () => {
  it('do the lower of the grant and the ceiling, and nothing on another agent’s own account', () => {
    expect(grantLevel({ type: 'shared', agent_id: null, ceiling: 'draft' }, 3, 'send')).toBe('draft');
    expect(grantLevel({ type: 'yours', agent_id: null, ceiling: 'read' }, 3, 'read')).toBe('read');
    expect(grantLevel({ type: 'agent', agent_id: 4, ceiling: 'send' }, 3, 'send')).toBeNull();
  });
  it('a grant on an account above standard restricts the agent', () => {
    const accounts = [acct(1, 'owner@private', { level: 'restricted', type: 'yours', ceiling: 'read' }), acct(2, 'Example Co'),
      acct(3, 'owner@home', { level: 'private', type: 'yours', ceiling: 'read' })];
    expect(privateAccounts([{ account_id: 2, level: 'send', resources: null }], accounts, 3)).toEqual([]);
    expect(privateAccounts([{ account_id: 1, level: 'read', resources: null }, { account_id: 3, level: 'read', resources: null }], accounts, 3))
      .toEqual([{ name: 'owner@private', level: 'restricted' }, { name: 'owner@home', level: 'private' }]);
  });
});

describe('changing one grant, on the Access tab or a cell of Settings → Access', () => {
  const g = (account_id: number, level: 'read' | 'draft' | 'send', resources: number[] | null = null) => ({ account_id, level, resources });
  it('replaces or removes one account’s grant, in loam’s order, so an unchanged set equals the saved one', () => {
    const grants = [g(1, 'send'), g(5, 'read', [50])];
    expect(withGrant(grants, 3, g(3, 'read'))).toEqual([g(1, 'send'), g(3, 'read'), g(5, 'read', [50])]);
    expect(withGrant(grants, 5, null)).toEqual([g(1, 'send')]);
    expect(withGrant(grants, 1, grants[0])).toEqual(grants);
  });
  it('a new level keeps the resources it was narrowed to; none ticked is the whole account', () => {
    expect(atLevel(5, 'draft', g(5, 'read', [50]))).toEqual(g(5, 'draft', [50]));
    expect(atLevel(5, 'read', null)).toEqual(g(5, 'read'));
    expect(atLevel(5, '', g(5, 'read'))).toBeNull();
    expect(withResource(g(5, 'read'), 51, true)).toEqual(g(5, 'read', [51]));
    expect(withResource(g(5, 'read', [51]), 50, true)).toEqual(g(5, 'read', [50, 51]));
    expect(withResource(g(5, 'read', [51]), 51, false)).toEqual(g(5, 'read'));
  });
  it('a cell says its level and the resources it’s narrowed to', () => {
    const a = acct(5, 'owner@private', { resources: [{ id: 50, name: 'Inbox' }, { id: 51, name: 'Follow-up' }] });
    expect(grantText(null, a)).toBe('');
    expect(grantText(g(5, 'read'), a)).toBe('read');
    expect(grantText(g(5, 'send', [51, 50]), a)).toBe('send: Inbox, Follow-up');
  });
  it('shows the consequence before you save, in the agent page’s words', () => {
    const accounts = [acct(1, 'assistant@', { type: 'agent', agent_id: 3 }), acct(5, 'owner@private', { type: 'yours', ceiling: 'read', level: 'restricted' }),
      acct(6, 'MM community')];
    const assistant = { id: 3, name: 'Assistant', scopes: ['assigned', 'write'] as Scope[] };
    expect(consequence(assistant, [g(1, 'send'), g(6, 'read')], accounts)).toBe(''); // standard accounts don't restrict it
    expect(consequence(assistant, [g(1, 'send'), g(5, 'read')], accounts)).toBe(restriction('Assistant', assistant.scopes, [{ name: 'owner@private', level: 'restricted' }]));
    expect(consequence(assistant, [g(5, 'read')], accounts)).toMatch(/^Assistant reads owner@private, a restricted account\. A run that has read any of it sends only to you/);
    // Already restricted by its loam access, it says every reason.
    expect(consequence({ ...assistant, scopes: ['read'] }, [g(5, 'read')], accounts)).toMatch(/^Assistant reads all goals and owner@private, a restricted account\. A run/);
    // Another agent's own account grants nothing, so it can't restrict either.
    expect(consequence({ ...assistant, id: 4 }, [g(1, 'read')], [{ ...accounts[0], level: 'private' }])).toBe('');
  });
});

describe('what an agent can do, from its draft', () => {
  const accounts = [
    acct(1, 'assistant@', { type: 'agent', agent_id: 3, resources: [{ id: 10, name: 'Inbox' }, { id: 11, name: 'Follow-up' }] }),
    acct(2, 'Example Co', { ceiling: 'draft' }),
    acct(5, 'owner@private', { type: 'yours', ceiling: 'read', level: 'restricted' }),
  ];
  it('says what it reads and writes, where it sends, who to, and its tools', () => {
    expect(capabilities({ scopes: ['read', 'write', 'calendar', 'contacts'], builtin_tools: ['bash', 'read', 'webfetch'],
      grants: [{ account_id: 1, level: 'send', resources: null }, { account_id: 2, level: 'send', resources: null }] }, accounts, 3)).toEqual([
      'Reads all goals and contacts · writes goals, calendar events and contacts',
      'Sends through assistant@ (send) · drafts to Example Co (draft)', // Example Co's ceiling is draft
      'Can only send to you, because it reads private data',
      'Read files, Shell, Web fetch during runs',
    ]);
  });
  it('an agent that reads only its goals sends to its allowlist; resources and switched-off accounts say so', () => {
    expect(capabilities({ scopes: ['assigned', 'write'], builtin_tools: [],
      grants: [{ account_id: 1, level: 'send', resources: [11] }] }, [{ ...accounts[0], enabled: false }], 3)).toEqual([
      'Reads only its own goals and those it’s mentioned on · writes goals',
      'Sends through assistant@ (send: Follow-up), switched off',
      'Sends to you and its allowlist; anything else waits for your approval',
      'No built-in tools during runs, only loam’s own',
    ]);
  });
  it('an agent with Reading says it reads your library', () => {
    expect(capabilities({ scopes: ['write', 'reading'], builtin_tools: [], grants: [] }, accounts, 3)[0])
      .toBe('Reads none of your goals · writes goals · reads your library');
  });
  it('a read grant on a private account restricts it; a grant it can’t use is left out', () => {
    expect(capabilities({ scopes: ['write'], builtin_tools: ['read'],
      grants: [{ account_id: 5, level: 'read', resources: null }, { account_id: 1, level: 'send', resources: null }] }, accounts, 4)).toEqual([
      'Reads none of your goals · writes goals',
      'Reads owner@private (read)',
      'Can only send to you, because it reads restricted data',
      'Read files during runs',
    ]);
  });
});

describe('what the agents remember about you', () => {
  const memory = (id: string | null, record_id: number | null = null, session = 'agent-1'): Memory => ({ id, record_id, agent_id: 1,
    text: `m ${id ?? record_id}`, created_at: '2026-10-20T12:00:00Z', comment_id: null, goal_id: null, source: null, run_id: null,
    restricted: true, waiting: id === null, level: null, times_derived: null, session, evidence: [] });
  it('adds an older page without the one a new memory pushed down from the page before (keys stay unique)', () => {
    const first = [memory(null, 9), memory('c3'), memory('c2')];
    const next = withPage(first, [memory('c2'), memory('c1')]); // c4 was made meanwhile: c2 is on page 2 now too
    expect(next.map(memoryKey)).toEqual(['waiting-9', 'c3', 'c2', 'c1']);
    expect(new Set(next.map(memoryKey)).size).toBe(next.length);
  });
  it('groups them by session, each group where its newest is, newest first within it', () => {
    const groups = bySession([memory('c5', null, 'goal-a'), memory('c4', null, 'other'), memory('c3', null, 'goal-a'), memory('c1', null, 'agent-3')]);
    expect(groups.map(([s, ms]) => [s, ms.map(memoryKey)])).toEqual([['goal-a', ['c5', 'c3']], ['other', ['c4']], ['agent-3', ['c1']]]);
    expect(bySession([])).toEqual([]);
  });
  it('marks a fact of Honcho’s card USER.md already says, by a plain text match', () => {
    const userMd = 'Works as a  teacher in Bern.\n\nHas two children.';
    expect(inUserMd('works as a teacher in bern', userMd)).toBe(true); // case, spacing and the full stop aside
    expect(inUserMd('Has two children.', userMd)).toBe(true);
    expect(inUserMd('Has three children', userMd)).toBe(false);
    expect(inUserMd('Teaches in Bern', userMd)).toBe(false); // nothing clever: the review compares them for real
    expect(inUserMd('.', userMd)).toBe(false);
  });
});

describe('a run’s audit', () => {
  it('names a run its Schedule started, before an earlier change removed it', () => {
    expect(TRIGGERS.schedule).toBe('Schedule (removed)');
  });
  it('names the tools it called, most used first, and what the gateway did', () => {
    expect(toolsLine([{ name: 'Bash', calls: 1, errors: 1 }, { name: 'Read', calls: 2, errors: 0 }])).toBe('Read 2× · Bash 1× (1 refused or failed)');
    expect(toolsLine(null)).toBe('');
  });
  it('says which skills a run had, and which its runtime loaded', () => {
    const skills = [{ id: 1, name: 'asd-ste100', version: 3 }, { id: 2, name: 'loam-check', version: 1 }, { id: 3, name: 'other', version: 2 }];
    expect(skillsLine({ skills, tools: [{ name: 'Skill(asd-ste100)', calls: 1, errors: 0 }, { name: 'skill(loam-check)', calls: 2, errors: 1 },
      { name: 'Skill(other)', calls: 1, errors: 1 }] })).toBe('asd-ste100 v3 (used), loam-check v1 (used), other v2');
    expect(skillsLine({ skills: [], tools: null })).toBe('');
    expect(skillsLine({ tools: null })).toBe('');  // a run from before skills
  });
  it('sums the assigned skills and names those whose other files need Read and whose scripts need bash', () => {
    const s = (id: number, name: string, file_count: number, size: number, has_scripts = false): SkillTarget =>
      ({ id, name, version: 1, description: '', size, file_count, has_scripts });
    const library = [s(1, 'plain', 1, 100), s(2, 'crm', 4, 2000, true), s(3, 'unused', 9, 5, true), s(4, 'refs', 2, 10)];
    expect(skillsNote([1, 2, 99], library, [])).toEqual({ size: 2100, needRead: ['crm'], needBash: ['crm'] });
    expect(skillsNote([1, 2], library, ['read'])).toEqual({ size: 2100, needRead: [], needBash: ['crm'] });
    expect(skillsNote([1, 2, 4], library, ['bash'])).toEqual({ size: 2110, needRead: [], needBash: [] }); // Shell opens them too
    expect(skillsNote([1, 4], library, [])).toEqual({ size: 110, needRead: ['refs'], needBash: [] }); // no scripts: bash isn't asked for
    expect(gatewayLine({ refused: 1, sent: 2 })).toBe('2 sent · 1 refused');
    expect(gatewayLine({})).toBe('');
    expect(memoryLine({ recall: 2, remember: 1, failed: 1 })).toBe('1 remembered · 2 recalled · 1 failed');
    expect(memoryLine({ episode: 1 })).toBe('1 episode kept');
    expect(memoryLine({ recall: 1, ask: 2 })).toBe('1 recalled · 2 asked');
    expect(memoryLine({ ask: 10, refused: 2 })).toBe('10 asked · 2 refused'); // past the cap
    expect(memoryLine({ search: 3 })).toBe('3 searched');
    expect(memoryLine({})).toBe('');
    expect(memoryLine(undefined)).toBe('');
  });
  it('reads a Claude Code transcript (stream-json)', () => {
    const lines = [
      { type: 'system', subtype: 'init', model: 'claude-haiku-4-5' },
      { type: 'assistant', message: { content: [{ type: 'text', text: 'Reading it.' }, { type: 'tool_use', id: 't1', name: 'Bash', input: { command: 'touch x' } }] } },
      { type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: 't1', is_error: true, content: 'No such tool available: Bash' }] } },
      { type: 'result', subtype: 'error_max_budget_usd', is_error: true, errors: ['Reached maximum budget ($0.5)'] },
    ].map((e) => JSON.stringify(e)).join('\n');
    expect(transcriptLines(lines)).toEqual([
      { kind: 'agent', text: 'Reading it.' }, { kind: 'call', text: 'Bash {"command":"touch x"}' },
      { kind: 'error', text: 'No such tool available: Bash' }, { kind: 'error', text: 'Ended: error_max_budget_usd, Reached maximum budget ($0.5)' },
    ]);
  });
  it('reads a Codex transcript (exec --json): its retries are notes, a failed command or turn an error', () => {
    const lines = [
      { type: 'thread.started', thread_id: 't1' }, { type: 'turn.started' },
      { type: 'error', message: 'Reconnecting... 2/5' },
      { type: 'item.completed', item: { id: 'i0', type: 'error', message: 'Falling back from WebSockets to HTTPS transport.' } },
      { type: 'item.completed', item: { id: 'i1', type: 'mcp_tool_call', server: 'loam', tool: 'me', arguments: {}, result: { content: [{ type: 'text', text: '{"id": 7}' }] }, error: null, status: 'completed' } },
      { type: 'item.completed', item: { id: 'i2', type: 'command_execution', command: "/bin/bash -lc 'false'", aggregated_output: 'no', exit_code: 1, status: 'failed' } },
      { type: 'item.completed', item: { id: 'i3', type: 'file_change', changes: [{ path: '/tmp/run/x.md', kind: 'add' }], status: 'completed' } },
      { type: 'item.completed', item: { id: 'i4', type: 'agent_message', text: 'Planned the week' } },
      { type: 'turn.failed', error: { message: 'unexpected status 401' } },
    ].map((e) => JSON.stringify(e)).join('\n');
    expect(transcriptLines(lines)).toEqual([
      { kind: 'note', text: 'Reconnecting... 2/5' }, { kind: 'call', text: 'mcp__loam__me {}' }, { kind: 'answer', text: '{"id": 7}' },
      { kind: 'call', text: "exec_command /bin/bash -lc 'false'" }, { kind: 'error', text: 'no' }, { kind: 'call', text: 'apply_patch add /tmp/run/x.md' },
      { kind: 'agent', text: 'Planned the week' }, { kind: 'error', text: 'unexpected status 401' },
    ]);
  });
  it('reads an OpenCode transcript, loam’s notes, and shows anything else as it is', () => {
    const lines = [
      JSON.stringify({ type: 'step_start', part: { type: 'step-start' } }),
      JSON.stringify({ type: 'tool_use', part: { tool: 'bash', state: { status: 'error', input: { command: 'ls' }, error: 'unavailable tool' } } }),
      JSON.stringify({ type: 'text', part: { text: 'done' } }),
      JSON.stringify({ type: 'user', loam_omitted: 2500000 }),
      JSON.stringify({ type: 'text', part: { text: 42 } }), // not text: shown as it is
      'not json',
      JSON.stringify({ type: 'loam_cut', at: 2000000 }),
      JSON.stringify({ type: 'error' }), // an error event with nothing in it: still an error
    ].join('\n');
    expect(transcriptLines(lines)).toEqual([
      { kind: 'call', text: 'bash {"command":"ls"}' }, { kind: 'error', text: 'unavailable tool' }, { kind: 'agent', text: 'done' },
      { kind: 'note', text: 'A user event of 2,500,000 characters, left out' }, { kind: 'note', text: '{"type":"text","part":{"text":42}}' },
      { kind: 'note', text: 'not json' }, { kind: 'note', text: 'Cut here: the transcript passed 2,000,000 characters' },
      { kind: 'error', text: 'error' },
    ]);
  });
});

describe('export to your Mac', () => {
  it('is refused, as loam refuses it, for every restricted agent', () => {
    const accounts = [acct(1, 'owner@private', { type: 'yours', ceiling: 'read', level: 'restricted' }), acct(2, 'community')];
    const tail = ', so it runs only in the runner, where it can reach nothing but loam and its model provider: it can’t be exported to your Mac.';
    expect(exportBlock('assistant', restrictedBy(['read', 'contacts']))).toBe(`assistant reads all goals and contacts${tail}`);
    expect(exportBlock('assistant', restrictedBy(['assigned', 'write'], privateAccounts([{ account_id: 1, level: 'read', resources: null }], accounts, 3))))
      .toBe(`assistant reads owner@private, a restricted account${tail}`);
    expect(exportBlock('assistant', restrictedBy(['assigned', 'write'], privateAccounts([{ account_id: 2, level: 'read', resources: null }], accounts, 3)))).toBe('');
  });
});

describe('versions', () => {
  it('diffs the soul line by line, with one line of context', () => {
    expect(lineDiff('a\nb\nc', 'a\nb\nc')).toEqual([]);
    expect(lineDiff('one\ntwo\nthree\nfour\nfive\nsix', 'one\ntwo\nTHREE\nfour\nfive\nsix\nseven')).toEqual([
      { op: ' ', text: '…' }, { op: ' ', text: 'two' }, { op: '-', text: 'three' }, { op: '+', text: 'THREE' }, { op: ' ', text: 'four' },
      { op: ' ', text: '…' }, { op: ' ', text: 'six' }, { op: '+', text: 'seven' },
    ]);
    expect(lineDiff('', 'You are Assistant.')).toEqual([{ op: '-', text: '' }, { op: '+', text: 'You are Assistant.' }]);
  });
  it('says which fields changed, in plain words, and "—" for a field the older version predates', () => {
    const v = (more: Partial<Version>): Version => ({ ...saved, version: 1, restored_from: null, current: false, created_at: '', ...more });
    const old = v({});
    delete old.builtin_tools; // saved before tools and cost limits existed
    delete old.max_cost_usd;
    expect(versionChanges(old, v({ builtin_tools: ['read'], scopes: ['assigned', 'write'], max_cost_usd: 0.5, soul_md: 'changed' }), [{ id: 1, name: 'assistant@' }])).toEqual([
      { label: 'loam access', before: 'Read and write', after: 'Read assigned goals and write' },
      { label: 'Built-in tools', before: '—', after: 'Read files' },
      { label: 'Cost per run', before: '—', after: '$0.5' },
    ]);
    expect(versionChanges(v({}), v({ grants: [] }), [{ id: 1, name: 'assistant@' }])).toEqual([{ label: 'Channels', before: 'assistant@: send', after: 'none' }]);
    expect(versionChanges(v({}), v({ max_runs_per_day: 5 }))).toEqual([{ label: 'Runs per day', before: '20', after: '5' }]);
    expect(versionChanges(v({}), v({ provider: 'anthropic' }))).toEqual([{ label: 'Runs on', before: 'Claude subscription', after: 'Anthropic API key' }]);
    expect(versionChanges(v({ skills: undefined }), v({ skills: [2, 5] }), [], [], [{ id: 2, name: 'asd-ste100' }])).toEqual([
      { label: 'Skills', before: '—', after: 'asd-ste100, skill 5 (deleted)' }]);
    expect(versionChanges(v({}), v({ skills: [] }))[0]).toEqual({ label: 'Skills', before: 'skill 2 (deleted), skill 5 (deleted)', after: 'none' });
  });
});

describe('the memory switch (ADR 0063 4a′)', () => {
  it('is on for a new agent and one saved before it, saves with the Access tab, and shows in the versions’ diff', () => {
    expect(formOf().memories).toBe(true);
    expect(formOf({ ...saved, keep_memories: undefined as unknown as boolean }).memories).toBe(true);
    expect(definitionOf({ ...formOf(saved), memories: false }).keep_memories).toBe(false);
    expect(dirtyTabs({ ...formOf(saved), memories: false }, saved)).toEqual(['access']);
    const v = (more: Partial<Version>): Version => ({ ...saved, version: 1, restored_from: null, current: false, created_at: '', ...more });
    expect(versionChanges(v({}), v({ keep_memories: false }))).toEqual([{ label: 'Memory', before: 'kept', after: 'not kept' }]);
    expect(versionChanges(v({ keep_memories: undefined }), v({ keep_memories: false }))).toEqual([{ label: 'Memory', before: '—', after: 'not kept' }]);
  });
});

describe('GitHub grants', () => {
  const account = { id: 9, name: 'Personal on GitHub', login: 'octo-owner', enabled: true, reads: ['issues', 'pull_requests'] };
  const repos: GitHubRepo[] = [{ id: 31, name: 'octo-owner/site', account_id: 9, level: 'standard', archived: false },
    { id: 32, name: 'octo-owner/notes', account_id: 9, level: 'private', archived: false },
    { id: 33, name: 'example-org/infra', account_id: 9, level: 'restricted', archived: false },
    { id: 41, name: 'example-org/handbook', account_id: 10, level: 'restricted', archived: false }];
  it('reaches the repositories it names, or every one of its account’s, as loam does', () => {
    expect(githubReach([{ account_id: 9, level: 'read', repos: [31] }], repos).map((r) => r.id)).toEqual([31]);
    expect(githubReach([{ account_id: 9, level: 'read', repos: null }], repos).map((r) => r.id)).toEqual([31, 32, 33]);
  });
  it('restricts the agent for a repository others or only you can read, and says so before you save', () => {
    expect(privateRepos([{ account_id: 9, level: 'read', repos: [31] }], repos)).toEqual([]);
    expect(privateRepos([{ account_id: 9, level: 'read', repos: null }], repos))
      .toEqual([{ name: 'octo-owner/notes', level: 'private' }, { name: 'example-org/infra', level: 'restricted' }]);
    expect(restriction('Reviewer', ['write'], [], [], [{ name: 'octo-owner/notes', level: 'private' }]))
      .toMatch(/^Reviewer reads octo-owner\/notes, a private repository\. A run that has read any of it sends only to you/);
    expect(capabilities({ scopes: ['write'], builtin_tools: [], grants: [], github_grants: [{ account_id: 9, level: 'read', repos: null }] }, [], 3, [],
      { accounts: [account], repos })).toEqual(['Reads none of your goals · writes goals', 'Reads GitHub: Personal on GitHub (every repository)',
      'Can only send to you, because it reads private data', 'No built-in tools during runs, only loam’s own']);
  });
  it('sets an account’s grant and ticks its repositories in loam’s order; none ticked can’t be saved', () => {
    const some = withGitHubGrant([], 9, { account_id: 9, level: 'read', repos: [33] });
    expect(withRepo(some[0], 31, true)).toEqual({ account_id: 9, level: 'read', repos: [31, 33] });
    expect(withGitHubGrant(some, 9, null)).toEqual([]);
    expect(formProblem({ ...formOf(saved), githubGrants: [withRepo(some[0], 33, false)] })).toMatch(/Pick a repository/);
    expect(dirtyTabs({ ...formOf(saved), githubGrants: some }, saved)).toEqual(['access']);
    expect(versionChanges({ ...saved, version: 1, restored_from: null, current: false, created_at: '', github_grants: undefined },
      { ...saved, version: 2, restored_from: null, current: false, created_at: '' }, [], [], [], { accounts: [account], repos })).toEqual([
      { label: 'GitHub', before: '—', after: 'Personal on GitHub: read octo-owner/site' }]);
  });
  it('says read and act in the summary and the versions, each write once you allow it (no Posts without asking)', () => {
    const acting = { account_id: 9, level: 'act' as const, repos: [31, 33] };
    expect(capabilities({ scopes: ['write'], builtin_tools: [], grants: [], github_grants: [acting] }, [], 3, [],
      { accounts: [account], repos })).toContain('Reads GitHub: Personal on GitHub (octo-owner/site, example-org/infra; writes there as you, each once you allow it)');
    expect(versionChanges({ ...saved, version: 1, restored_from: null, current: false, created_at: '', github_grants: [{ ...acting, level: 'read' }] },
      { ...saved, version: 2, restored_from: null, current: false, created_at: '', github_grants: [acting] }, [], [], [],
      { accounts: [account], repos })).toEqual([{ label: 'GitHub', before: 'Personal on GitHub: read octo-owner/site, example-org/infra',
      after: 'Personal on GitHub: read and act on octo-owner/site, example-org/infra' }]);
  });
});

describe('vault grants', () => {
  const vaults: VaultTarget[] = [{ id: 7, name: 'Personal', source_level: 'restricted', level: 'write', health: 'ok', note_count: 5 },
    { id: 8, name: 'Shared', source_level: 'standard', level: 'read', health: 'ok', note_count: 2 }];
  it('restricts the agent for a grant on a vault above standard, and says so before you save', () => {
    expect(privateVaults([{ vault_id: 7, level: 'read' }, { vault_id: 8, level: 'read' }], vaults)).toEqual([{ name: 'Personal', level: 'restricted' }]);
    expect(restriction('Curator', ['write'], [], [{ name: 'Personal', level: 'restricted' }])).toMatch(/^Curator reads Personal, a restricted vault\. A run that has read any of it sends only to you/);
  });
  it('says what it may do on each vault, the vault’s own permission capping a write grant', () => {
    expect(capabilities({ scopes: ['write'], builtin_tools: [], grants: [], vault_grants: [{ vault_id: 7, level: 'write' }, { vault_id: 8, level: 'write' }] },
      [], 3, vaults)).toEqual(['Reads none of your goals · writes goals', 'Reads and writes the notes in Personal · reads the notes in Shared',
      'Can only send to you, because it reads restricted data', 'No built-in tools during runs, only loam’s own']);
  });
  it('counts every calendar for all goals, and your profile toward the level it reads at once it gets it (ADR 0066)', () => {
    const data = { accounts: [], vaults: [], repos: [], own: OWN_START, calendars: [{ name: 'Family', level: 'private' as const }] };
    expect(clearanceNeeds({ scopes: ['read', 'write'], grants: [] }, data, 4)).toEqual([{ name: 'All goals', level: 'restricted' },
      { name: 'Family, a calendar', level: 'private' }]);
    expect(clearanceNeeds({ scopes: ['assigned', 'write'], grants: [] }, data, 4)).toEqual([]); // no calendar without all goals
    expect(profileNeed(OWN_START, 'restricted', true)).toEqual([{ name: 'Your profile', level: 'restricted' }]);
    expect(profileNeed(OWN_START, 'standard', true)).toEqual([]); // not cleared for it: never handed it
    expect(profileNeed(OWN_START, 'restricted', false)).toEqual([]); // none held yet
    expect(definitionLevel([...clearanceNeeds({ scopes: ['assigned', 'write'], grants: [] }, data, 4), ...profileNeed(OWN_START, 'restricted', true)]))
      .toBe('restricted'); // an assigned-only agent with your profile can't write a standard vault
  });
  it('marks an agent on Who can see what at the level loam’s reach puts it: up to its clearance, your profile counted', () => {
    const data = { accounts: [], vaults: [{ id: 7, name: 'Diary', source_level: 'private' as const }], repos: [], own: OWN_START };
    const reach = { calendars: [{ name: 'Family', level: 'private' as const }], profile_held: false };
    const agent = (clearance: 'standard' | 'restricted' | 'private', scopes: Scope[], vault = false) =>
      ({ id: 4, scopes, grants: [], vault_grants: vault ? [{ vault_id: 7, level: 'read' as const }] : [], github_grants: [], clearance });
    expect(readsAt(agent('restricted', ['assigned', 'write']), data, reach)).toBe('standard'); // nothing above standard, no profile yet
    expect(readsAt(agent('restricted', ['assigned', 'write']), data, { ...reach, profile_held: true })).toBe('restricted'); // handed your profile
    expect(readsAt(agent('standard', ['assigned', 'write']), data, { ...reach, profile_held: true })).toBe('standard'); // not cleared for it
    expect(readsAt(agent('restricted', ['assigned', 'write'], true), data, reach)).toBe('standard'); // a private vault above it: dormant
    expect(readsAt(agent('private', ['assigned', 'write'], true), data, reach)).toBe('private');
    expect(readsAt(agent('restricted', ['read', 'write']), data, reach)).toBe('restricted'); // all goals; the private calendar is above it
    expect(readsAt(agent('private', ['read', 'write']), data, reach)).toBe('private'); // the calendar all goals reads
  });
  it('names on Who can see what’s mark what it counts: your profile too, never a source above its clearance', () => {
    const data = { accounts: [{ id: 3, name: 'owner@example.org', type: 'shared' as const, agent_id: null, ceiling: 'send' as const, level: 'private' as const, enabled: true, resources: [] }],
      vaults: [{ id: 7, name: 'Diary', source_level: 'private' as const }], repos: [], own: OWN_START };
    const reach = { calendars: [{ name: 'Family', level: 'private' as const }], profile_held: true };
    const agent = (clearance: 'standard' | 'restricted' | 'private', scopes: Scope[]) =>
      ({ id: 4, scopes, grants: [{ account_id: 3, level: 'read' as const, resources: null }], vault_grants: [{ vault_id: 7, level: 'read' as const }], github_grants: [], clearance });
    expect(readsAbove(agent('restricted', ['assigned', 'write']), data, reach)).toEqual(['your profile']); // the vault and account are above it
    expect(readingNote('Assistant', readsAbove(agent('restricted', ['assigned', 'write']), data, reach)))
      .toMatch(/^Assistant reads your profile\. A run that has read any of it sends only to you/);
    expect(readsAbove(agent('restricted', ['read', 'contacts', 'write']), data, reach)).toEqual(['all goals', 'your profile']); // contacts and Family: private
    expect(readsAbove(agent('private', ['read', 'contacts', 'write']), data, reach)).toEqual(['all goals', 'contacts', 'Family, a private calendar',
      'owner@example.org, a private account', 'Diary, a private vault', 'your profile']);
    expect(readsAbove(agent('standard', ['assigned', 'write']), data, reach)).toEqual([]); // not cleared for your profile
    expect(readsAbove(agent('restricted', ['assigned', 'write']), data, { ...reach, profile_held: false })).toEqual([]); // no profile yet
    // All goals above its clearance is dormant (loam/agents.py live_scopes): it reads no calendar, so neither mark nor tooltip counts one.
    const work = { calendars: [{ name: 'Work', level: 'restricted' as const }], profile_held: false };
    const goalsPrivate = { ...data, own: { ...OWN_START, goals: 'private' as const } };
    expect(readsAbove(agent('restricted', ['read', 'write']), goalsPrivate, work)).toEqual([]);
    expect(readsAt(agent('restricted', ['read', 'write']), goalsPrivate, work)).toBe('standard');
    expect(readsAbove(agent('restricted', ['read', 'write']), data, work)).toEqual(['all goals', 'Work, a restricted calendar']);
  });
  it('says an agent can’t write to a vault below the level it reads at (ADR 0066)', () => {
    const work: VaultTarget = { id: 9, name: 'Work', source_level: 'standard', level: 'write', health: 'ok', note_count: 3 };
    expect(writeRefused('restricted', 'write', work)).toBe(true);
    expect(writeRefused('standard', 'write', work)).toBe(false); // reads nothing above standard: it writes
    expect(writeRefused('restricted', 'read', work)).toBe(false); // nothing to refuse
    expect(writeRefused('restricted', 'write', vaults[0])).toBe(false); // a restricted vault takes its writes
    expect(writeRefused('private', 'write', vaults[0])).toBe(true); // a private reader's don't go there
    expect(writeRefused('restricted', 'write', vaults[1])).toBe(false); // loam only reads it: no write either way
    expect(definitionLevel([])).toBe('standard');
    expect(definitionLevel([{ name: 'All goals', level: 'restricted' }, { name: 'Contacts', level: 'private' }])).toBe('private');
    const repo: GitHubRepo = { id: 33, account_id: 9, name: 'example-org/infra', level: 'restricted', archived: false };
    expect(actNote('private', { account_id: 9, level: 'act', repos: [33] }, repo))
      .toBe('It reads private data, and example-org/infra is restricted: a run acts there only until it reads something above restricted');
    expect(actNote('restricted', { account_id: 9, level: 'act', repos: [33] }, repo)).toBe(''); // at its level: it writes
    expect(actNote('private', { account_id: 9, level: 'read', repos: [33] }, repo)).toBe(''); // it only reads
    expect(capabilities({ scopes: ['write'], builtin_tools: [], grants: [], vault_grants: [{ vault_id: 7, level: 'read' }, { vault_id: 9, level: 'write' }] },
      [], 3, [...vaults, work])[1]).toBe('Reads the notes in Personal · reads the notes in Work (can’t write there: it reads restricted data)');
    expect(capabilities({ scopes: ['write'], builtin_tools: [], grants: [], vault_grants: [{ vault_id: 9, level: 'write' }] },
      [], 3, [...vaults, work])[1]).toBe('Reads and writes the notes in Work'); // reads nothing private
  });
  it('sets, changes and removes one vault’s grant, in loam’s order', () => {
    expect(withVaultGrant([{ vault_id: 8, level: 'read' }], 7, 'write')).toEqual([{ vault_id: 7, level: 'write' }, { vault_id: 8, level: 'read' }]);
    expect(withVaultGrant([{ vault_id: 7, level: 'write' }], 7, '')).toEqual([]);
  });
});

describe('clearance (ADR 0066)', () => {
  const accounts = [acct(1, 'owner@private', { type: 'yours', ceiling: 'read', level: 'restricted' }), acct(2, 'Example Co'),
    acct(3, 'assistant@', { type: 'agent', agent_id: 9, level: 'private' })];
  const vaults = [{ id: 7, name: 'Personal', source_level: 'private' as const }, { id: 8, name: 'Shared', source_level: 'standard' as const }];
  const repos: GitHubRepo[] = [{ id: 31, name: 'octo-owner/site', account_id: 9, level: 'standard', archived: false },
    { id: 32, name: 'octo-owner/notes', account_id: 9, level: 'private', archived: false }];
  const data = { accounts, vaults, repos, own: OWN_START };
  it('says what a definition reads, each with its level, as loam does', () => {
    expect(clearanceNeeds({ scopes: ['read', 'contacts', 'write'], grants: [{ account_id: 1, level: 'read', resources: null }, { account_id: 3, level: 'send', resources: null }],
      vault_grants: [{ vault_id: 7, level: 'read' }], github_grants: [{ account_id: 9, level: 'read', repos: [32] }] }, data, 4)).toEqual([
      { name: 'All goals', level: 'restricted' }, { name: 'Contacts', level: 'private' }, { name: 'owner@private, an account', level: 'restricted' },
      { name: 'Personal, a vault', level: 'private' }, { name: 'octo-owner/notes, a repository', level: 'private' }]); // another agent's account grants nothing
    expect(clearanceNeeds({ scopes: ['assigned', 'write'], grants: [] }, data, 4)).toEqual([]); // your share, at standard
    expect(clearanceNeeds({ scopes: ['read', 'write'], grants: [] }, { ...data, own: { ...OWN_START, goals: 'standard' } }, 4)).toEqual([{ name: 'All goals', level: 'standard' }]);
  });
  it('refuses to save above the clearance, in loam’s words, and says nothing at it', () => {
    const needs = [{ name: 'All goals', level: 'restricted' as const }, { name: 'Contacts', level: 'private' as const }];
    expect(clearanceProblem('crm', 'restricted', needs)).toBe('Contacts is private, above crm’s clearance (restricted): raise its clearance (Access)');
    expect(clearanceProblem('crm', 'private', needs)).toBe('');
    expect([aboveClearance('private', 'restricted'), aboveClearance('restricted', 'restricted'), aboveClearance('standard', 'private')]).toEqual([true, false, false]);
  });
  it('restricts by loam’s own levels, and refuses export above standard clearance', () => {
    expect(privateSources(['read', 'write'], { ...OWN_START, goals: 'standard' })).toEqual([]);
    expect(privateSources(['read', 'contacts'])).toEqual(['all goals', 'contacts']);
    expect(exportBlock('helper', [], 'restricted')).toMatch(/^helper’s clearance is restricted, so it runs only in the runner/);
    expect(exportBlock('helper', [], 'standard')).toBe('');
    expect(formOf().clearance).toBe(NEW_AGENT);
    expect(dirtyTabs({ ...formOf(saved), clearance: 'private' }, saved)).toEqual(['access']);
  });
});

describe('#private goals on the agent page (loam.goals.visible)', () => {
  it('warns only an agent cleared private that reads all goals: its runs that read a #private goal are private', () => {
    expect(privateGoalsNote('private', 'read')).toBe(
      "This agent's runs that read a #private goal are private: give its report tasks a restricted ceiling.");
    expect([privateGoalsNote('private', 'assigned'), privateGoalsNote('private', ''), privateGoalsNote('restricted', 'read')]).toEqual(['', '', '']);
  });
  it('names #private notes for an agent cleared private with a vault grant (loam.notes.saw)', () => {
    expect(privateGoalsNote('private', 'read', 1)).toBe(
      "This agent's runs that read a #private goal, or are handed a #private note, are private: give its report tasks a restricted ceiling.");
    expect(privateGoalsNote('private', 'assigned', 2)).toBe(
      "This agent's runs that are handed a #private note (read, listed, found or linked to) are private: give its report tasks a restricted ceiling.");
    expect(privateGoalsNote('restricted', 'assigned', 2)).toBe('');
  });
});

describe('a task’s ceiling (loam.levels.under)', () => {
  it('its runs read up to the lower of the clearance and the ceiling; none is the clearance', () => {
    expect([underCeiling('private', 'restricted'), underCeiling('restricted', 'private'), underCeiling('private', null), underCeiling('standard', 'standard')])
      .toEqual(['restricted', 'restricted', 'private', 'standard']);
  });
  it('the details say what its runs read, and that #private goals are hidden below private, in the levels’ names', () => {
    expect(ceilingNote('reporter', 'private', 'restricted')).toBe('Its runs read up to restricted; #private goals, notes, mail, events and meetings and everything above it are hidden from them.');
    expect(ceilingNote('reporter', 'private', null)).toBe('Its runs read up to private.');
    expect(ceilingNote('helper', 'restricted', 'private'))
      .toBe("Its runs read up to restricted (helper's clearance is restricted, at or below the ceiling); #private goals, notes, mail, events and meetings and everything above it are hidden from them.");
  });
});
