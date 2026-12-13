import { describe, expect, it } from 'vitest';
import { countdown, installCommand, meta, nextAction, notice, removeText, STATE_LABEL, type Provider, type ProviderState } from './providers';

const chatgpt = (state: ProviderState, used: string[] = []): Provider => ({
  kind: 'chatgpt', label: 'ChatGPT', state, where: state === 'not_connected' ? null : 'loam', saved_at: null, expires_around: null,
  runtimes: ['opencode', 'codex'], egress: 'chatgpt.com', add: 'device_code', runnable: true, not_built: null,
  used_by: used.map((name, i) => ({ id: i + 1, name, shell: false })), message: null,
});
const claude = (state: ProviderState, used: string[] = []): Provider => ({ ...chatgpt(state, used), kind: 'claude', label: 'Claude', runtimes: ['claude-code'], add: 'host' });

describe('Providers', () => {
  it('each non-connected state has exactly one next action; Connected and Set on the computer loam runs on have none', () => {
    const states = Object.keys(STATE_LABEL) as ProviderState[];
    expect(Object.fromEntries(states.map((s) => [s, nextAction(chatgpt(s))]))).toEqual({
      connected: null, expiring: 'Make a new token', expired: 'Make a new token', needs_sign_in: 'Sign in again', unreadable: 'Sign in again',
      elsewhere: null, unavailable: null, not_connected: 'Connect',
    });
    expect(Object.fromEntries(states.map((s) => [s, nextAction(claude(s))]))).toEqual({
      connected: null, expiring: 'Make a new token', expired: 'Make a new token', needs_sign_in: 'Sign in again', unreadable: 'Make a new token',
      elsewhere: null, unavailable: null, not_connected: 'Set it up',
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

  it('gives Claude’s token on the host with the runtimes the runner has, and counts the code down', () => {
    expect(installCommand(['opencode', 'claude-code'])).toBe('bash install.sh --agents claude-code,opencode');
    expect(installCommand(['opencode'])).toBe('bash install.sh --agents claude-code,opencode'); // adds Claude Code
    expect(installCommand(null)).toBe('bash install.sh --agents claude-code');
    expect(countdown(15 * 60 * 1000)).toBe('15:00');
    expect(countdown(61_500)).toBe('1:02');
    expect(countdown(-5)).toBe('0:00');
  });
});
