// Settings → Agents → Providers (loam.providers, ADR 0071): what agents run on, a card each, as GET /providers answers
// it. Each card shows one state, and every state but Connected, Set on the computer loam runs on and Can’t be checked
// now (Infisical out of reach: try again later) has exactly one next action. Claude's token goes in on the computer loam
// runs on (Anthropic's terms, ADR 0062): its card shows the command, never a field. An API key is pasted on its card,
// checked by loam with its service first: Anthropic's (#74), or OpenRouter's (#75), whose card says the key's credit as
// the last check said, and warns when the key has no limit.

export type ProviderState = 'connected' | 'expiring' | 'expired' | 'needs_sign_in' | 'failing' | 'unreadable' | 'elsewhere' | 'unavailable' | 'not_connected';
export type UsedBy = { id: number; name: string; shell: boolean };
/** An OpenRouter key's credit as loam's last check said, in US dollars: its limit (null: none) and what's left of it. */
export type Credit = { limit: number | null; left: number | null; used: number; checked_at: string };
export type Provider = {
  kind: 'chatgpt' | 'claude' | 'anthropic' | 'openrouter'; label: string; state: ProviderState; where: 'loam' | 'elsewhere' | null; saved_at: string | null;
  expires_around: string | null; runtimes: string[]; egress: string; add: 'device_code' | 'host' | 'api_key'; runnable: boolean | null;
  not_built: string | null; used_by: UsedBy[]; message: string | null; credit?: Credit | null;
};
export type Providers = { providers: Provider[]; runtimes: string[] | null };

export const STATE_LABEL: Record<ProviderState, string> = {
  connected: 'Connected', expiring: 'Expiring', expired: 'Expired', needs_sign_in: 'Needs sign-in', failing: 'Failing', unreadable: 'Can’t be read',
  elsewhere: 'Set on the computer loam runs on', unavailable: 'Can’t be checked now', not_connected: 'Not connected',
};
/** The status chip's tone (docs/UI.md rule 23). */
export const TONE: Record<ProviderState, 'ok' | 'attention' | 'failed' | 'off'> = {
  connected: 'ok', elsewhere: 'ok', expiring: 'attention', expired: 'failed', needs_sign_in: 'attention', failing: 'failed', unreadable: 'failed',
  unavailable: 'attention', not_connected: 'off',
};
const RUNTIME_NAMES: Record<string, string> = { 'claude-code': 'Claude Code', codex: 'Codex', opencode: 'OpenCode' };

/** "a", "a and b", "a, b and c" (or `word` for and). */
export const join = (xs: string[], word = 'and') => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} ${word} ${xs[xs.length - 1]}`);

/** An API key's service, where its keys are made and deleted, and the key in words (loam.providers' BRAND, CONSOLE, KEY_NAME). */
export const KEYS: Record<string, { brand: string; console: string; key: string }> = {
  anthropic: { brand: 'Anthropic', console: 'console.anthropic.com', key: 'Anthropic API key' },
  openrouter: { brand: 'OpenRouter', console: 'openrouter.ai/keys', key: 'OpenRouter key' },
};

/** "$6.90 left of a $10.00 limit", or "No limit · $3.10 used". */
export const creditText = (c: Credit) => {
  const usd = (n: number) => `$${n.toFixed(2)}`;
  if (c.limit === null) return `No limit · ${usd(c.used)} used`;
  return c.left === null ? `A ${usd(c.limit)} limit, what’s left unknown` : `${usd(c.left)} left of a ${usd(c.limit)} limit`;
};
/** The warning on an OpenRouter key with no credit limit: nothing caps what its agents spend (ADR 0071). */
export const NO_LIMIT = 'This key has no credit limit, so agents can spend without a cap. Make a key with a limit at openrouter.ai and replace this one.';

/** "Codex and OpenCode", the provider's runtimes by name. */
export const runtimeNames = (p: Provider, word = 'and') => join([...p.runtimes].sort().map((r) => RUNTIME_NAMES[r] ?? r), word);

/** How a key set on the computer loam runs on is replaced: Infisical is read at each check, .env only when loam starts. */
const THERE = 'in Infisical, then press Check now; in .env, then restart loam';

/** The card's one next action, for a state that has one: what the button says. */
export function nextAction(p: Provider): string | null {
  if (p.state === 'not_connected') return p.kind === 'claude' ? 'Set it up' : 'Connect';
  if (p.add === 'api_key' && p.state === 'failing') return p.where === 'elsewhere' ? 'Check now' : 'Replace the key'; // set on that computer: replaced there (#81)
  if (p.add === 'api_key') return p.state === 'unreadable' ? 'Save it again' : null;
  if (p.state === 'needs_sign_in' || (p.state === 'unreadable' && p.kind === 'chatgpt')) return 'Sign in again';
  if (p.state === 'expiring' || p.state === 'expired' || p.state === 'unreadable') return 'Make a new token';
  return null;
}

/** The line under the card's name: what it is, what runs on it and who uses it; its pitch while it isn't connected. */
export function meta(p: Provider): string {
  if (p.state === 'not_connected' || p.state === 'unavailable') {
    return { chatgpt: 'For ChatGPT Plus or Pro. Agents run in Codex or OpenCode, within your plan’s limits.',
      claude: 'For Claude Pro or Max. Agents run in Claude Code, within your plan’s limits. Set up on the computer loam runs on.',
      anthropic: 'Claude models without a subscription, billed per use at Anthropic. Added here, in the browser.',
      openrouter: 'Models from many companies with one key, billed per use at OpenRouter. Agents run in OpenCode.' }[p.kind];
  }
  const used = p.used_by.map((a) => a.name);
  return [p.add === 'api_key' ? 'API key, billed per use' : `${p.label} subscription`, `runs in ${runtimeNames(p)}`,
    used.length ? `used by ${join(used)}` : 'used by no agent yet'].join(' · ');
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
  if (p.state === 'failing') return `${KEYS[p.kind].brand} didn’t accept the key at the last check: ${who ? `${who} can’t run` : 'no agent can run on it'}. Make a new key at ${KEYS[p.kind].console} and ${p.where === 'elsewhere' ? `replace this one on the computer loam runs on: ${THERE}` : 'replace this one'}.`;
  if (p.state === 'unreadable') {
    const what = p.kind === 'chatgpt' ? ['the login', 'sign in again'] : p.add === 'api_key' ? ['the key', 'save it again'] : ['the token', 'make a new one'];
    return `loam can’t read ${what[0]}: its own key changed since it was saved. ${who ? `${who} can’t run` : 'No agent can run on it'} until you ${what[1]}.`;
  }
  if (p.credit?.limit === null && (p.state === 'connected' || p.state === 'elsewhere')) return NO_LIMIT;
  return null;
}

/** What Remove says before it asks for the code: the agents that stop, and what it doesn't do. */
export function removeText(p: Provider): string {
  const who = users(p);
  return `Remove ${p.add === 'api_key' ? `the ${KEYS[p.kind].key}` : p.label}? ${who ? `${who} will stop running until it’s connected again.` : 'No agent runs on it.'} ${p.add === 'api_key'
    ? `This removes loam’s copy. To revoke the key itself, delete it at ${KEYS[p.kind].console}.` : 'This removes loam’s copy of the login; your ChatGPT account isn’t changed.'}`;
}

/** What the agent page says under Runs on when its provider can't run it now, before the link to Providers; null when it
 *  can (or loam couldn't say). `who`: the agent's name. */
export function runsOnNotice(p: Provider | undefined, who: string): string | null {
  if (!p) return null;
  const what = { chatgpt: 'the ChatGPT login', claude: 'your Claude token', anthropic: 'the Anthropic API key', openrouter: 'the OpenRouter key' }[p.kind];
  if (p.state === 'not_connected') {
    return p.kind === 'claude' ? `Your Claude subscription isn’t set up, so ${who} can’t run on it. Set it up in`
      : `${p.add === 'api_key' ? `The ${KEYS[p.kind].key}` : p.label} isn’t connected, so ${who} can’t run on it. Connect it in`;
  }
  if (p.state === 'needs_sign_in') return `OpenAI ended loam’s ChatGPT login, so ${who} can’t run until you sign in again in`;
  if (p.state === 'expired') return `Your Claude token likely expired, so ${who} can’t run until you make a new one in`;
  if (p.state === 'failing') return `${KEYS[p.kind].brand} didn’t accept the key at the last check, so ${who}’s runs fail ${p.where === 'elsewhere' ? 'until it’s replaced on the computer loam runs on: its card says how, in' : 'until you replace it in'}`;
  if (p.state === 'unreadable') return `loam can’t read ${what}, so ${who} can’t run until it’s saved again in`;
  return null;
}

/** The command that gives loam Claude's token on its computer: install.sh --agents with the runtimes the runner has and
 *  Claude Code, so it adds Claude's token and builds nothing anew that's there already. */
export const installCommand = (runtimes: string[] | null) => `bash install.sh --agents ${[...new Set([...(runtimes ?? []), 'claude-code'])].sort().join(',')}`;

/** Whether agents can run now: a provider whose card works (Connected, Expiring, or set on the computer loam runs on)
 *  with a runtime the runner has. Setup's Agents step and Make it intelligent read it; loam.agent_setup `runs_on` picks
 *  a new assistant's provider by the same rule. */
export const works = (c: Providers) => c.providers.some((p) => ['connected', 'expiring', 'elsewhere'].includes(p.state) && p.runnable !== false);

/** The command that adds agents to an install without them: install.sh --agents with the runtimes the runner has, or
 *  Claude Code and OpenCode, which run every provider (Claude, ChatGPT, an Anthropic or OpenRouter key). */
export const agentsCommand = (runtimes: string[] | null) => `bash install.sh --agents ${(runtimes?.length ? [...runtimes].sort() : ['claude-code', 'opencode']).join(',')}`;

/** What a new assistant would run on (GET /agent-setup/assistant): `kind` its provider's card, `model` "" Claude Code's own. */
export type Plan = { kind: string; model: string; max_cost_usd: number };
/** Where a new assistant runs, its model and what caps its spending, in words: on OpenCode loam can't stop a run at a
 *  cost, so on OpenRouter only the key's own credit limit does, if it has one. `who`: the sentence's subject; with no
 *  cap (`max_cost_usd` 0, a new curator's), it says so. */
export function runsOn(p: Plan, who = 'It') {
  const cap = `$${p.max_cost_usd}`;
  const none = ', with no cap on what a run costs: set one on its page in Settings → Agents';
  if (p.kind === 'openrouter') return `${who} runs on your OpenRouter key, with the model ${p.model}: the newest there that can use loam’s tools. loam can’t stop its runs at a cost there: only a credit limit you set on the key at openrouter.ai caps what it spends.`;
  if (p.kind === 'chatgpt') return `${who} runs on your ChatGPT plan, with the model ${p.model}.`;
  if (p.kind === 'anthropic') return `${who} runs on your Anthropic API key, with Claude Code’s own model${p.max_cost_usd ? `, and stops a run once it costs ${cap}` : none}.`;
  return `${who} runs on your Claude plan, with Claude Code’s own model${p.max_cost_usd ? `, and stops a run once it uses ${cap} of your plan` : none}.`;
}

/** "14:32" left of a countdown, from milliseconds; never below 0:00. */
export function countdown(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
