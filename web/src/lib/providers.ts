// Settings → Agents → Providers (loam.providers, ADR 0071): what agents run on, a card each, as GET /providers answers
// it. Each card shows one state, and every state but Connected, Set on the computer loam runs on and Can’t be checked
// now (Infisical out of reach: try again later) has exactly one next action. Claude's token goes in on the computer loam runs on (Anthropic's terms, ADR 0062): its card shows the
// command, never a field.

export type ProviderState = 'connected' | 'expiring' | 'expired' | 'needs_sign_in' | 'unreadable' | 'elsewhere' | 'unavailable' | 'not_connected';
export type UsedBy = { id: number; name: string; shell: boolean };
export type Provider = {
  kind: 'chatgpt' | 'claude'; label: string; state: ProviderState; where: 'loam' | 'elsewhere' | null; saved_at: string | null;
  expires_around: string | null; runtimes: string[]; egress: string; add: 'device_code' | 'host'; runnable: boolean | null;
  not_built: string | null; used_by: UsedBy[]; message: string | null;
};
export type Providers = { providers: Provider[]; runtimes: string[] | null };

export const STATE_LABEL: Record<ProviderState, string> = {
  connected: 'Connected', expiring: 'Expiring', expired: 'Expired', needs_sign_in: 'Needs sign-in', unreadable: 'Can’t be read',
  elsewhere: 'Set on the computer loam runs on', unavailable: 'Can’t be checked now', not_connected: 'Not connected',
};
/** The status chip's tone (docs/UI.md rule 23). */
export const TONE: Record<ProviderState, 'ok' | 'attention' | 'failed' | 'off'> = {
  connected: 'ok', elsewhere: 'ok', expiring: 'attention', expired: 'failed', needs_sign_in: 'attention', unreadable: 'failed',
  unavailable: 'attention', not_connected: 'off',
};
const RUNTIME_NAMES: Record<string, string> = { 'claude-code': 'Claude Code', codex: 'Codex', opencode: 'OpenCode' };

/** "a", "a and b", "a, b and c" (or `word` for and). */
export const join = (xs: string[], word = 'and') => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} ${word} ${xs[xs.length - 1]}`);

/** "Codex and OpenCode", the provider's runtimes by name. */
export const runtimeNames = (p: Provider, word = 'and') => join([...p.runtimes].sort().map((r) => RUNTIME_NAMES[r] ?? r), word);

/** The card's one next action, for a state that has one: what the button says. */
export function nextAction(p: Provider): string | null {
  if (p.state === 'not_connected') return p.kind === 'claude' ? 'Set it up' : 'Connect';
  if (p.state === 'needs_sign_in' || (p.state === 'unreadable' && p.kind === 'chatgpt')) return 'Sign in again';
  if (p.state === 'expiring' || p.state === 'expired' || p.state === 'unreadable') return 'Make a new token';
  return null;
}

/** The line under the card's name: what it is, what runs on it and who uses it; its pitch while it isn't connected. */
export function meta(p: Provider): string {
  if (p.state === 'not_connected' || p.state === 'unavailable') {
    return p.kind === 'chatgpt'
      ? 'For ChatGPT Plus or Pro. Agents run in Codex or OpenCode, within your plan’s limits.'
      : 'For Claude Pro or Max. Agents run in Claude Code, within your plan’s limits. Set up on the computer loam runs on.';
  }
  const used = p.used_by.map((a) => a.name);
  return [`${p.label} subscription`, `runs in ${runtimeNames(p)}`, used.length ? `used by ${join(used)}` : 'used by no agent yet'].join(' · ');
}

/** The agents on it, by name: "assistant and curator", or null when none is. */
const users = (p: Provider) => (p.used_by.length ? join(p.used_by.map((a) => a.name)) : null);

/** A notice for a state that needs you, in words; null for one that doesn't. */
export function notice(p: Provider, expires: string): string | null {
  const who = users(p);
  if (p.state === 'needs_sign_in') return `OpenAI ended loam’s login: ${who ? `${who} can’t run` : 'no agent can run on it'} until you sign in again.`;
  if (p.state === 'unavailable') return p.message;
  if (p.state === 'expired') return `Your Claude token likely expired around ${expires}: make a new one. ${who ? `${who} can’t run` : 'No agent can run on it'} until then.`;
  if (p.state === 'expiring') return `Your Claude token expires around ${expires}. Make a new one before then${who ? `, or ${who} ${p.used_by.length === 1 ? 'stops' : 'stop'} running` : ''}.`;
  if (p.state === 'unreadable') {
    const what = p.kind === 'chatgpt' ? ['the login', 'sign in again'] : ['the token', 'make a new one'];
    return `loam can’t read ${what[0]}: its own key changed since it was saved. ${who ? `${who} can’t run` : 'No agent can run on it'} until you ${what[1]}.`;
  }
  return null;
}

/** What Remove says before it asks for the code: the agents that stop, and what it doesn't do. */
export function removeText(p: Provider): string {
  const who = users(p);
  return `Remove ${p.label}? ${who ? `${who} will stop running until it’s connected again.` : 'No agent runs on it.'} This removes loam’s copy of the login; your ChatGPT account isn’t changed.`;
}

/** The command that gives loam Claude's token on its computer: install.sh --agents with the runtimes the runner has and
 *  Claude Code, so it adds Claude's token and builds nothing anew that's there already. */
export const installCommand = (runtimes: string[] | null) => `bash install.sh --agents ${[...new Set([...(runtimes ?? []), 'claude-code'])].sort().join(',')}`;

/** "14:32" left of a countdown, from milliseconds; never below 0:00. */
export function countdown(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
