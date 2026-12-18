import { describe, expect, it } from 'vitest';
import { agentsCommand, countdown, creditText, installCommand, meta, nextAction, NO_LIMIT, notice, removeText, runsOn, runsOnNotice, STATE_LABEL, works, type Provider, type ProviderState } from './providers';

const chatgpt = (state: ProviderState, used: string[] = []): Provider => ({
  kind: 'chatgpt', label: 'ChatGPT', state, where: state === 'not_connected' ? null : 'loam', saved_at: null, expires_around: null,
  runtimes: ['opencode', 'codex'], egress: 'chatgpt.com', add: 'device_code', runnable: true, not_built: null,
  used_by: used.map((name, i) => ({ id: i + 1, name, shell: false })), message: null,
});
const claude = (state: ProviderState, used: string[] = []): Provider => ({ ...chatgpt(state, used), kind: 'claude', label: 'Claude', runtimes: ['claude-code'], add: 'host' });
const anthropic = (state: ProviderState, used: string[] = []): Provider => ({ ...claude(state, used), kind: 'anthropic', label: 'Anthropic API key', add: 'api_key' });
const openrouter = (state: ProviderState, limit: number | null = 10): Provider => ({ ...anthropic(state), kind: 'openrouter', label: 'OpenRouter',
  runtimes: ['opencode'], egress: 'openrouter.ai', credit: { limit, left: limit === null ? null : 6.9, used: 3.1, checked_at: '2026-12-13T09:00:00.000Z' } });

describe('Providers', () => {
  it('each non-connected state has exactly one next action; Connected and Set on the computer loam runs on have none', () => {
    const states = Object.keys(STATE_LABEL) as ProviderState[];
    expect(Object.fromEntries(states.map((s) => [s, nextAction(chatgpt(s))]))).toEqual({
      connected: null, expiring: 'Make a new token', expired: 'Make a new token', needs_sign_in: 'Sign in again', failing: null, unreadable: 'Sign in again',
      elsewhere: null, unavailable: null, not_connected: 'Connect',
    }); // failing is an API key's alone
    expect(Object.fromEntries(states.map((s) => [s, nextAction(claude(s))]))).toEqual({
      connected: null, expiring: 'Make a new token', expired: 'Make a new token', needs_sign_in: 'Sign in again', failing: null, unreadable: 'Make a new token',
      elsewhere: null, unavailable: null, not_connected: 'Set it up',
    });
    expect(Object.fromEntries(['connected', 'failing', 'unreadable', 'elsewhere', 'unavailable', 'not_connected'].map((s) => [s, nextAction(anthropic(s as ProviderState))]))).toEqual({
      connected: null, failing: 'Replace the key', unreadable: 'Save it again', elsewhere: null, unavailable: null, not_connected: 'Connect',
    });
  });

  it('says what a card is, who uses it, and what stops while it needs you', () => {
    expect(meta(chatgpt('connected', ['assistant', 'curator']))).toBe('ChatGPT subscription · runs in Codex and OpenCode · used by assistant and curator');
    expect(meta(claude('elsewhere'))).toBe('Claude subscription · runs in Claude Code · used by no agent yet');
    expect(meta(claude('not_connected'))).toMatch(/^For Claude Pro or Max\. .*Set up on the computer loam runs on\.$/);
    expect(notice(chatgpt('needs_sign_in', ['assistant', 'curator', 'reviewer']), '')).toBe('OpenAI ended loam’s login: assistant, curator and reviewer can’t run until you sign in again.');
    expect(notice(chatgpt('needs_sign_in'), '')).toBe('OpenAI ended loam’s login: no agent can run on it until you sign in again.');
    expect(notice(claude('expiring', ['assistant']), '13 Dec 2027')).toBe('Your Claude token expires around 13 Dec 2027. Make a new one before then, or assistant stops running.');
    expect(notice(claude('expired', ['assistant']), '13 Dec 2026')).toBe('Your Claude token likely expired around 13 Dec 2026: make a new one. assistant can’t run until then.');
    expect(notice({ ...claude('unavailable'), message: 'loam can’t reach Infisical to see whether it has your Claude token. Try again later.' }, ''))
      .toBe('loam can’t reach Infisical to see whether it has your Claude token. Try again later.');
    expect(notice(claude('unreadable'), '')).toBe('loam can’t read the token: its own key changed since it was saved. No agent can run on it until you make a new one.');
    expect(notice(chatgpt('connected'), '')).toBeNull();
    expect(removeText(chatgpt('connected', ['assistant']))).toBe('Remove ChatGPT? assistant will stop running until it’s connected again. This removes loam’s copy of the login; your ChatGPT account isn’t changed.');
  });

  it('says an Anthropic API key is billed per use, what stops while it’s refused, and where to revoke it', () => {
    expect(meta(anthropic('connected', ['assistant']))).toBe('API key, billed per use · runs in Claude Code · used by assistant');
    expect(meta(anthropic('not_connected'))).toBe('Claude models without a subscription, billed per use at Anthropic. Added here, in the browser.');
    expect(notice(anthropic('failing', ['assistant']), '')).toBe('Anthropic didn’t accept the key at the last check: assistant can’t run. Make a new key at console.anthropic.com and replace this one.');
    expect(notice(anthropic('unreadable'), '')).toBe('loam can’t read the key: its own key changed since it was saved. No agent can run on it until you save it again.');
    expect(removeText(anthropic('connected'))).toBe('Remove the Anthropic API key? No agent runs on it. This removes loam’s copy. To revoke the key itself, delete it at console.anthropic.com.');
  });

  it('says an OpenRouter key’s credit, warns when it has no limit, and where to make and revoke one', () => {
    expect(meta(openrouter('not_connected'))).toBe('Models from many companies with one key, billed per use at OpenRouter. Agents run in OpenCode.');
    expect(meta(openrouter('connected'))).toBe('API key, billed per use · runs in OpenCode · used by no agent yet');
    expect([creditText(openrouter('connected').credit!), creditText(openrouter('connected', null).credit!)]).toEqual(['$6.90 left of a $10.00 limit', 'No limit · $3.10 used']);
    expect(creditText({ ...openrouter('connected').credit!, left: null })).toBe('A $10.00 limit, what’s left unknown'); // never $0.00
    expect(notice(openrouter('connected'), '')).toBeNull();
    expect(notice(openrouter('connected', null), '')).toBe(NO_LIMIT);
    expect(notice(openrouter('elsewhere', null), '')).toBe(NO_LIMIT);
    expect(notice({ ...openrouter('connected'), credit: null }, '')).toBeNull(); // not checked since loam started: nothing to say yet
    expect(notice(openrouter('failing'), '')).toBe('OpenRouter didn’t accept the key at the last check: no agent can run on it. Make a new key at openrouter.ai/keys and replace this one.');
    expect(removeText(openrouter('connected'))).toBe('Remove the OpenRouter key? No agent runs on it. This removes loam’s copy. To revoke the key itself, delete it at openrouter.ai/keys.');
    expect(runsOnNotice(openrouter('not_connected'), 'scout')).toBe('The OpenRouter key isn’t connected, so scout can’t run on it. Connect it in');
    expect(runsOnNotice(openrouter('failing'), 'scout')).toBe('OpenRouter didn’t accept the key at the last check, so scout’s runs fail until you replace it in');
    expect(runsOnNotice(openrouter('unreadable'), 'scout')).toBe('loam can’t read the OpenRouter key, so scout can’t run until it’s saved again in');
  });

  it('gives a refused key set on the computer loam runs on Check now, not Replace the key, and says how it’s replaced there (#81)', () => {
    const there = { ...openrouter('failing'), where: 'elsewhere' as const, credit: null };
    expect(nextAction(there)).toBe('Check now'); // Replace the key's dialog could only answer 409 secret_elsewhere
    expect(notice(there, '')).toBe('OpenRouter didn’t accept the key at the last check: no agent can run on it. Make a new key at openrouter.ai/keys and replace this one on the computer loam runs on: in Infisical, then press Check now; in .env, then restart loam.');
    expect(runsOnNotice({ ...anthropic('failing'), where: 'elsewhere' }, 'assistant')).toBe(
      'Anthropic didn’t accept the key at the last check, so assistant’s runs fail until it’s replaced on the computer loam runs on: its card says how, in');
  });

  it('tells an agent’s page when what it runs on can’t run it now', () => {
    expect(runsOnNotice(anthropic('not_connected'), 'assistant')).toBe('The Anthropic API key isn’t connected, so assistant can’t run on it. Connect it in');
    expect(runsOnNotice(anthropic('failing'), 'assistant')).toBe('Anthropic didn’t accept the key at the last check, so assistant’s runs fail until you replace it in');
    expect(runsOnNotice(chatgpt('needs_sign_in'), 'assistant')).toBe('OpenAI ended loam’s ChatGPT login, so assistant can’t run until you sign in again in');
    expect(runsOnNotice(claude('unreadable'), 'assistant')).toBe('loam can’t read your Claude token, so assistant can’t run until it’s saved again in');
    expect(runsOnNotice(claude('not_connected'), 'assistant')).toBe('Your Claude subscription isn’t set up, so assistant can’t run on it. Set it up in');
    expect(runsOnNotice(chatgpt('not_connected'), 'assistant')).toBe('ChatGPT isn’t connected, so assistant can’t run on it. Connect it in');
    for (const ok of [anthropic('connected'), claude('elsewhere'), chatgpt('expiring'), undefined]) expect(runsOnNotice(ok, 'assistant')).toBeNull();
  });

  it('gives Claude’s token on the host with the runtimes the runner has, and counts the code down', () => {
    expect(installCommand(['opencode', 'claude-code'])).toBe('bash install.sh --agents claude-code,opencode');
    expect(installCommand(['opencode'])).toBe('bash install.sh --agents claude-code,opencode'); // adds Claude Code
    expect(installCommand(null)).toBe('bash install.sh --agents claude-code');
    expect(agentsCommand(null)).toBe('bash install.sh --agents claude-code,opencode'); // without agents: every provider runs
    expect(agentsCommand([])).toBe('bash install.sh --agents claude-code,opencode');
    expect(agentsCommand(['opencode', 'codex'])).toBe('bash install.sh --agents codex,opencode'); // built, the orchestrator not answering: as it is
    expect(countdown(15 * 60 * 1000)).toBe('15:00');
    expect(countdown(61_500)).toBe('1:02');
    expect(countdown(-5)).toBe('0:00');
  });

  it('says what a new assistant runs on, its model, and what caps it: never a cap loam can’t enforce', () => {
    const plan = (kind: string, model = '') => runsOn({ kind, model, max_cost_usd: 2 });
    expect(plan('openrouter', 'vendor/model-1')).toBe('It runs on your OpenRouter key, with the model vendor/model-1: the newest there that can use loam’s tools. loam can’t stop its runs at a cost there: only a credit limit you set on the key at openrouter.ai caps what it spends.');
    expect(plan('chatgpt', 'gpt-6.1-sol')).toBe('It runs on your ChatGPT plan, with the model gpt-6.1-sol.');
    expect(plan('anthropic')).toBe('It runs on your Anthropic API key, with Claude Code’s own model, and stops a run once it costs $2.');
    expect(plan('claude')).toBe('It runs on your Claude plan, with Claude Code’s own model, and stops a run once it uses $2 of your plan.');
    expect(runsOn({ kind: 'claude', model: '', max_cost_usd: 0 }, 'The curator')).toBe(
      'The curator runs on your Claude plan, with Claude Code’s own model, with no cap on what a run costs: set one on its page in Settings → Agents.');
  });

  it('says agents can run once a card works with a runtime the runner has', () => {
    const cards = (...providers: Provider[]) => ({ providers, runtimes: null });
    expect(works(cards(chatgpt('not_connected'), claude('connected')))).toBe(true);
    expect(works(cards(claude('elsewhere')))).toBe(true);
    expect(works(cards(anthropic('expiring')))).toBe(true);
    expect(works(cards({ ...chatgpt('connected'), runnable: false }, claude('not_connected')))).toBe(false); // the runner has no Codex or OpenCode
    expect(works(cards(chatgpt('needs_sign_in'), anthropic('failing'), claude('unavailable'), openrouter('unreadable')))).toBe(false);
  });
});
