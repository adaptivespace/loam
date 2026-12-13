// Agents: who an agent is and what it may do in loam. Only the owner's session changes them.

import { dayLabel, shortPeriod } from './format';
import type { Horizon } from './periods';

// read: all goals; assigned: only its own (assigned to it or created by it), their subgoals and comments, and those it's
// mentioned on; it writes only to those. Never both.
export type Scope = 'read' | 'assigned' | 'write' | 'calendar' | 'contacts' | 'reading';
export type Runtime = 'claude-code' | 'codex' | 'opencode';
export type Tool = 'bash' | 'edit' | 'glob' | 'grep' | 'read' | 'webfetch' | 'websearch' | 'write';
export type Level = 'read' | 'draft' | 'send';
// A grant on a gateway account: resources are its source ids, or null for the whole account.
export type Grant = { account_id: number; level: Level; resources: number[] | null };
// A vault grant: read a vault's notes, or read and write them.
export type VaultLevel = 'read' | 'write';
export type VaultGrant = { vault_id: number; level: VaultLevel };
// A source's level (ADR 0066, loam/levels.py): above standard, reading it raises a run to it.
export type SourceLevel = 'standard' | 'restricted' | 'private';
export const SOURCE_LEVELS: SourceLevel[] = ['standard', 'restricted', 'private'];
/** The levels' names and what each means, in the owner's words: the only names a level has, in the UI, the docs and
 *  what agents are told. Never "Sensitive", "Only you" or "Open"; and "Restricted" means only the level. */
export const LEVEL_NAMES: Record<SourceLevel, string> = { standard: 'Standard', restricted: 'Restricted', private: 'Private' };
export const LEVEL_MEANS: Record<SourceLevel, string> = {
  private: 'Only you. Only agents cleared for private read it, and whatever they make goes only to you or to places only you read.',
  restricted: 'Sensitive, but others may read it. Agents that read it write only to restricted or private places, and send messages only to you.',
  standard: 'Not sensitive.',
};
/** A source an agent's grants reach, with its level: why it's restricted (loam/agents.py restricted). */
export type Levelled = { name: string; level: SourceLevel };
/** Loam's own levels (GET /levels, loam/levels.py OWN): goals, contacts, your library, and your profile's two. */
export type OwnLevels = Record<'goals' | 'contacts' | 'reading' | 'profile_read' | 'profile_write', SourceLevel>;
/** What each starts at (migration 0128), until GET /levels answers. */
export const OWN_START: OwnLevels = { goals: 'restricted', contacts: 'private', reading: 'restricted', profile_read: 'restricted', profile_write: 'private' };
/** A new agent's clearance (the owner, 2026-12-01): any other takes the 6-digit code. */
export const NEW_AGENT: SourceLevel = 'restricted';
/** Whether a source at `level` is above `clearance`: an agent with it reads nothing there (loam/levels.py above). */
export const aboveClearance = (level: SourceLevel, clearance: SourceLevel): boolean => SOURCE_LEVELS.indexOf(level) > SOURCE_LEVELS.indexOf(clearance);
/** What a task's runs read up to (loam.levels.under): its agent's clearance, or the task's ceiling when
 *  that's lower. No ceiling (null) is the clearance. */
export const underCeiling = (clearance: SourceLevel, ceiling: SourceLevel | null): SourceLevel =>
  ceiling !== null && aboveClearance(clearance, ceiling) ? ceiling : clearance;
/** What the details say of a task's ceiling, in its levels' names. */
export function ceilingNote(agent: string, clearance: SourceLevel, ceiling: SourceLevel | null): string {
  const reads = underCeiling(clearance, ceiling);
  const hidden = aboveClearance('private', reads) ? '; #private goals, notes, mail, events and meetings and everything above it are hidden from them' : '';
  return `Its runs read up to ${reads}${ceiling !== null && reads === clearance ? ` (${agent}'s clearance is ${clearance}, at or below the ceiling)` : ''}${hidden}.`;
}
/** What the agent page says, beside its clearance, of an agent cleared `private` that reads all goals
 *  (loam.goals.visible): a run of it whose answer holds a #private goal is private (loam.goals.answered).
 *  With `vaults` (its vault grants, loam.notes.saw): a run that's handed a #private note (read, listed,
 *  found, or a link that reaches it) is private too. "" for any other. */
export function privateGoalsNote(clearance: SourceLevel, reads: AgentForm['reads'], vaults = 0): string {
  if (clearance !== 'private') return '';
  if (reads === 'read')
    return `This agent's runs that read a #private goal${vaults ? ', or are handed a #private note,' : ''} are private: give its report tasks a restricted ceiling.`;
  return vaults ? "This agent's runs that are handed a #private note (read, listed, found or linked to) are private: give its report tasks a restricted ceiling." : '';
}
/** A vault as a grant is judged against (GET /vaults, your session: every vault, `level` the most a grant may be,
 *  `source_level` the vault's own). */
export type VaultTarget = { id: number; name: string; source_level: SourceLevel; level: VaultLevel; health: string; note_count: number };
// A GitHub grant: read, or read and act (part 4: it writes nothing until 4c), on some of an account's repositories
// (source ids), or every one switched on (null).
export type GitHubLevel = 'read' | 'act';
// With `act`, every write waits in Approvals unless you allowed its kind always there (Settings → Sources).
export type GitHubGrant = { account_id: number; level: GitHubLevel; repos: number[] | null };
/** GitHub as a grant is judged against (GET /github/repos, your session: every account, and its repositories switched on,
 *  each with its level as loam last checked: public is standard, a private one restricted or private). */
export type GitHubAccount = { id: number; name: string; login: string; enabled: boolean; reads: string[] };
export type GitHubRepo = { id: number; name: string; account_id: number; level: SourceLevel; archived: boolean };
export type Definition = {
  name: string; description: string; soul_md: string; runtime: Runtime; model: string; scopes: Scope[];
  provider: string; // an API key's provider (`anthropic`), or '' for the runtime's subscription (ADR 0071)
  builtin_tools: Tool[]; max_runs_per_day: number; grants: Grant[]; max_sends_per_hour: number;
  max_cost_usd: number; // 0: no limit
  keep_transcripts: boolean; // off unless you turn it on
  vault_grants: VaultGrant[];
  max_chats_per_day: number; // chat turns have their own daily cap
  skills: number[]; // skill ids, each at its latest version when a run starts
  github_grants: GitHubGrant[];
  keep_memories: boolean; // ADR 0063 4a′: on unless you turn it off; off, it keeps nothing new and still recalls
  clearance: SourceLevel; // ADR 0066: it reads nothing above it; changing it takes the 6-digit code
};
export type Agent = Definition & { id: number; state: 'enabled' | 'paused'; run_requested_at: string | null; version: number; created_at: string;
  modified_at: string };
// A version saved before tools, the daily cap and grants existed lacks them.
type Later = 'builtin_tools' | 'max_runs_per_day' | 'grants' | 'max_sends_per_hour' | 'max_cost_usd' | 'keep_transcripts' | 'vault_grants' | 'max_chats_per_day' | 'skills'
  | 'github_grants' | 'keep_memories' | 'clearance' | 'provider';
export type Version = Omit<Definition, Later> & Partial<Pick<Definition, Later>> &
  { version: number; restored_from: number | null; current: boolean; created_at: string };
export type GatewayAction = 'sent' | 'refused' | 'held' | 'approved' | 'discarded' | 'failed';
export type Run = {
  id: number; agent_id: number; agent: string; version: number; trigger: 'schedule' | 'manual' | 'inbox' | 'chat'; status: 'running' | 'ok' | 'failed' | 'expired';
  started_at: string; expires_at: string; ended_at: string | null; exit_code: number | null; cost_usd: number | null; summary: string | null;
  // the tools the runtime called (null: none reported), its gateway actions, and whether a transcript is kept.
  tools: { name: string; calls: number; errors: number }[] | null; gateway: Partial<Record<GatewayAction, number>>; transcript: boolean;
  notes?: { vault_id: number; path: string; action: 'create' | 'update' | 'append'; commit: string }[]; // the notes it wrote
  memory: Partial<Record<'remember' | 'recall' | 'ask' | 'search' | 'failed' | 'refused' | 'episode', number>>; // its remember and recall calls (failed ones apart): 1 when it kept its episode: its questions to memory: its searches of what happened: its asks refused past the cap
  skills?: { id: number; name: string; version: number }[]; // the skill versions it got at its start
};
/** A skill as the agent page offers it (GET /skills, your session: each at its latest version). */
export type SkillTarget = { id: number; name: string; version: number; description: string; size: number; file_count: number; has_scripts: boolean };

/** What a soul writes for your chief of staff (ADR 0039): loam puts that agent's name there when a run starts. */
export const CHIEF_OF_STAFF = '{{chief_of_staff}}';

export const RUNTIMES: [Runtime, string][] = [['claude-code', 'Claude Code'], ['opencode', 'OpenCode'], ['codex', 'Codex']];
/** The runtimes on your ChatGPT subscription (ADR 0006, ADR 0051): the agent page offers your account's models for them. */
export const onChatGPT = (runtime: Runtime) => runtime === 'opencode' || runtime === 'codex';

/** What an agent runs on, as the agent page's Runs on offers it (ADR 0071): a provider of loam.providers' registry, which
 *  GET /providers answers by `kind`. `provider` is what the agent saves: an API key's kind, or '' for its runtime's
 *  subscription; `runtimes` what it runs, the first a new pick's. Mirrors the registry, as EGRESS mirrors the hosts files. */
export const RUNS_ON: { kind: string; label: string; provider: string; runtimes: Runtime[]; reach: string }[] = [
  { kind: 'chatgpt', label: 'ChatGPT subscription', provider: '', runtimes: ['opencode', 'codex'],
    reach: 'On your ChatGPT subscription, within its limits. Its runs reach chatgpt.com only.' },
  { kind: 'claude', label: 'Claude subscription', provider: '', runtimes: ['claude-code'],
    reach: 'On your Claude subscription, within its limits, in Claude Code. Its runs reach api.anthropic.com only.' },
  { kind: 'anthropic', label: 'Anthropic API key', provider: 'anthropic', runtimes: ['claude-code'],
    reach: 'On your Anthropic API key, billed per use, in Claude Code. Its runs reach api.anthropic.com only. The monthly spend limit of the key’s workspace, in the Claude Console, is the cap on what it spends.' },
  { kind: 'openrouter', label: 'OpenRouter', provider: 'openrouter', runtimes: ['opencode'],
    reach: 'On your OpenRouter key, billed per use, in OpenCode. Its runs reach openrouter.ai only, on a network of their own. Cost per run isn’t enforced on OpenRouter: the key’s credit limit is your cap.' },
];
/** The kind of provider an agent runs on: its `provider`, or its runtime's subscription. */
export const runsOn = (f: { provider?: string; runtime: Runtime }) => RUNS_ON.find((o) => o.kind === f.provider)?.kind ?? (onChatGPT(f.runtime) ? 'chatgpt' : 'claude');
/** Runs on `kind`: what the agent saves, keeping its runtime when the provider runs it. */
export function pickRunsOn(kind: string, runtime: Runtime): { provider: string; runtime: Runtime } {
  const o = RUNS_ON.find((x) => x.kind === kind) ?? RUNS_ON[1];
  return { provider: o.provider, runtime: o.runtimes.includes(runtime) ? runtime : o.runtimes[0] };
}
/** Where the agent page asks for its Model list: the provider's models (GET /providers/{kind}/models), for ChatGPT those
 *  its runtime can run; null on Claude's subscription, whose model is typed (loam asks Anthropic nothing with its token). */
export function modelsPath(f: { provider: string; runtime: Runtime }): string | null {
  if (f.provider) return `/providers/${f.provider}/models`;
  return onChatGPT(f.runtime) ? `/providers/chatgpt/models?runtime=${f.runtime}` : null;
}
/** The Runtime list of an agent: Codex only when loam's agent runner has it (GET /agents' `runtimes`; null: loam
 *  doesn't know, so it isn't offered), or the agent runs on it already, so a saved one never vanishes from the form.
 *  Claude Code and OpenCode are offered as before; Settings → Agents says when the runner lacks one. */
export const runtimeOptions = (built: string[] | null, current: Runtime | null): [Runtime, string][] =>
  RUNTIMES.filter(([r]) => r !== 'codex' || current === 'codex' || !!built?.includes('codex'));
// Built-in runtime tools, as loam names them. Anything not ticked is denied: runs are headless, nothing can ask.
export const TOOLS: [Tool, string][] = [
  ['read', 'Read files'], ['glob', 'Find files'], ['grep', 'Search files'], ['edit', 'Edit files'], ['write', 'Write files'],
  ['bash', 'Shell'], ['webfetch', 'Web fetch'], ['websearch', 'Web search'],
];

/** The hosts a run can reach besides loam, by what it runs on (runsOn): its provider's, the one host its egress proxy
 *  lets through (runner/egress-*.hosts; tests/test_runner.py keeps these equal). Per-agent hosts aren't built. */
export const EGRESS: Record<string, string[]> = { claude: ['api.anthropic.com'], anthropic: ['api.anthropic.com'], chatgpt: ['chatgpt.com'],
  openrouter: ['openrouter.ai'] };

// 'schedule': a run its Schedule started, before an earlier change removed it; the run log still lists those.
export const TRIGGERS: Record<Run['trigger'], string> = { schedule: 'Schedule (removed)', manual: 'Run now', inbox: 'Inbox', chat: 'Chat' };

const OPENAI_MODEL = /^(openai\/)?(gpt|o\d|codex)[\w.-]*$/; // as loam checks an OpenCode or Codex agent's model (loam/agents.py)
export const isOpenAIModel = (model: string) => OPENAI_MODEL.test(model.trim());
/** The agent's model as a list names it: itself, or a saved `openai/<id>` as `<id>`, as ChatGPT's lists name ids alone
 *  (OpenRouter's name `openai/<id>` itself). */
const asOffered = (offered: string[], model: string) => (offered.includes(model.trim()) ? model.trim() : model.trim().replace(/^openai\//, ''));

/** The Model list of an agent whose provider lists its models (modelsPath): for OpenCode or Codex the models your
 *  ChatGPT account offers that its runtime can run, the first marked as the default (`first`), and the agent's own model
 *  at the end when it isn't among them (any more), so a saved one never vanishes from the form unseen. A saved
 *  `openai/<id>` stays as saved when `<id>` is offered. */
export function modelOptions(offered: string[], current: string, first = ' (default)'): { value: string; label: string }[] {
  const bare = asOffered(offered, current);
  const options = offered.map((m, i) => ({ value: m === bare ? current : m, label: i === 0 ? `${m}${first}` : m }));
  if (bare && !offered.includes(bare)) options.push({ value: current, label: `${current} (can't run now)` });
  return options;
}

/** The Model an OpenCode or Codex agent gets once its runtime's list is in: its own when the list has it, or when it's
 *  what the agent is saved with on this runtime (kept, marked "can't run now", so it never changes unseen);
 *  else the list's first, the rule scripts/runner-check.sh picks its check agent's model by: the first model your
 *  account offers that the runtime can run. */
export function modelFor(offered: string[], model: string, runtime: Runtime, saved: { runtime: Runtime; model: string } | null): string {
  if (offered.includes(asOffered(offered, model)) || (saved?.runtime === runtime && saved.model === model)) return model;
  return offered[0] ?? model;
}

/** The daily cap on the agent page: "3 of 20 runs today", and whether it's reached. Every run counts, whatever
 *  started it; loam refuses Run now once it's reached, and the agent isn't due again until tomorrow. */
export function runsToday(today: number, max: number): { label: string; capped: boolean } {
  return { label: `${today} of ${max} run${max === 1 ? '' : 's'} today`, capped: today >= max };
}

/** What the cost limit per run does for a runtime: Claude Code enforces it, OpenCode and Codex can't; on OpenRouter, the
 *  key's credit limit is the cap (ADR 0071). */
export function costLimitNote(runtime: Runtime, max: number | null, provider = ''): string {
  if (provider === 'openrouter') return 'Cost per run isn’t enforced on OpenRouter: the key’s credit limit is your cap.';
  if (runtime === 'opencode') return 'Not enforced for OpenCode: it has no cost limit, and prices a run on your ChatGPT subscription at 0.';
  if (runtime === 'codex') return 'Not enforced for Codex: it has no cost limit, and reports no price for a run on your ChatGPT subscription.';
  return max ? `Claude Code stops a run once its API-equivalent cost reaches $${max}; the last model response can take it a little over. 0: no limit.`
    : '0: no limit. With a limit, Claude Code stops a run once its API-equivalent cost reaches it.';
}

// --- runs and their audit ----------------------------------------------------------------------------------

/** "Read 2× · Bash 1× (1 refused or failed)": the tools a run called, most used first; '' when it called none. */
export function toolsLine(tools: Run['tools']): string {
  return [...(tools ?? [])].sort((a, b) => b.calls - a.calls || a.name.localeCompare(b.name))
    .map((t) => `${t.name} ${t.calls}×${t.errors ? ` (${t.errors} refused or failed)` : ''}`).join(' · ');
}

const ACTIONS: GatewayAction[] = ['sent', 'held', 'refused', 'failed', 'approved', 'discarded'];
/** "1 sent · 2 held · 1 refused": what the gateway did with the run's messages; '' when it sent none. */
export const gatewayLine = (g: Run['gateway']): string => ACTIONS.filter((a) => g[a]).map((a) => `${g[a]} ${a}`).join(' · ');
const MEMORY: [keyof Run['memory'], string][] = [['remember', 'remembered'], ['recall', 'recalled'], ['ask', 'asked'], ['search', 'searched'], ['failed', 'failed'], ['refused', 'refused'], ['episode', 'episode kept']];
/** The notes a run wrote, briefly: the file names, at most three, then how many more. */
export function notesLine(n: Run['notes']): string {
  if (!n?.length) return '';
  const names = [...new Set(n.map((x) => x.path.split('/').pop()!))];
  return names.slice(0, 3).join(', ') + (names.length > 3 ? ` and ${names.length - 3} more` : '');
}
export const memoryLine = (m: Run['memory'] | undefined): string => MEMORY.filter(([k]) => m?.[k]).map(([k, word]) => `${m![k]} ${word}`).join(' · ');
/** "plain-words v3 (used), loam-check v1": the skills a run got, each "(used)" when its runtime's skill tool loaded it
 *  without an error (Skill(<name>) for Claude Code, skill(<name>) for OpenCode, in its tools); '' when it got none. */
export function skillsLine(r: Pick<Run, 'skills' | 'tools'>): string {
  const used = (name: string) => (r.tools ?? []).some((t) => (t.name === `Skill(${name})` || t.name === `skill(${name})`) && t.calls > t.errors);
  return (r.skills ?? []).map((s) => `${s.name} v${s.version}${used(s.name) ? ' (used)' : ''}`).join(', ');
}

/** One of your messages a fact was concluded from, as loam's own records have it: `gone`, with no text, once
 *  loam no longer has it (its words never come back from Honcho). */
export type Evidence = { id: string; source: 'comment' | 'message' | null; at: string | null; goal_id: string | null; comment_id: string | null;
  message_id: number | null; text: string | null; gone: boolean; restricted: boolean };
/** A group of User & Memory's list: a goal's session, a conversation's, an agent's episode, an agent's own
 *  memories, your contact decisions, or `other` (a session loam doesn't know). */
export type MemorySession = { id: string; kind: 'goal' | 'conversation' | 'episode' | 'agent' | 'decision' | 'other'; goal_id?: string; title?: string | null;
  channel?: string | null; account?: string | null; contact?: string | null; agent_id?: number; run_id?: number };
/** What an agent remembers about you, on User & Memory: `id` is Honcho's (null while it waits), `record_id`
 *  loam's; `goal_id`, the goal your comment is on. Honcho's `level` and `times_derived`, its group
 *  (`session`, a MemorySession's id) and its evidence. */
export type Memory = { id: string | null; record_id: number | null; agent_id: number; text: string; created_at: string;
  source: 'agent' | 'message' | 'comment' | 'chat' | 'run' | 'words' | null; run_id: number | null; comment_id: string | null; goal_id: string | null;
  restricted: boolean; mark?: SourceLevel; waiting: boolean; level: 'explicit' | 'deductive' | 'inductive' | 'contradiction' | null; times_derived: number | null;
  session: string; evidence: Evidence[];
  /** One of your contact decisions': where it opens, the first contact it names that's still there, or null. */
  link?: string | null };
export const memoryKey = (m: Memory) => m.id ?? `waiting-${m.record_id}`;
/** The memories by group, in the order they're listed (newest first): each group where its newest is, so a later
 *  page's memory joins its group wherever that is. */
export function bySession(memories: Memory[]): [string, Memory[]][] {
  const groups = new Map<string, Memory[]>();
  for (const m of memories) groups.set(m.session, [...(groups.get(m.session) ?? []), m]);
  return [...groups];
}
/** Whether USER.md already says a fact of Honcho's card: a plain text match, case, spacing and a closing full
 *  stop aside. Nothing clever: USER.md's nightly review compares them for real. */
export function inUserMd(fact: string, userMd: string): boolean {
  const plain = (t: string) => t.toLowerCase().replace(/\s+/g, ' ').trim();
  const said = plain(fact).replace(/[.!]+$/, '');
  return said !== '' && plain(userMd).includes(said);
}
/** The memories shown, then a later page's: one shown already (a memory made since pushed it down a page) once only. */
export function withPage(shown: Memory[], page: Memory[]): Memory[] {
  const seen = new Set(shown.map(memoryKey));
  return [...shown, ...page.filter((m) => !seen.has(memoryKey(m)))];
}

export type TranscriptLine = { kind: 'agent' | 'call' | 'answer' | 'error' | 'note'; text: string };
const clipped = (text: string, max: number) => (text.length > max ? `${text.slice(0, max)}…` : text);
const shown = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v) ?? '');

/** A transcript (the runtime's JSON events, one per line: Claude Code's stream-json, OpenCode's --format json or Codex's exec --json) as
 *  lines to read: what the agent said, each tool it called with its input, what came back, errors, and loam's notes.
 *  Bookkeeping events (a session starting, a step's end) are left out; a line that isn't JSON is shown as it is. */
export function transcriptLines(content: string): TranscriptLine[] {
  const out: TranscriptLine[] = [];
  const result = (body: unknown) => (Array.isArray(body) ? body.map((b) => (b?.type === 'text' ? b.text : `[${b?.type}]`)).join('\n') : shown(body));
  const event = (e: any) => { // whatever the runtime printed: a field of the wrong type throws, and the line shows as it is
    if (e.loam_omitted) out.push({ kind: 'note', text: `A ${e.type} event of ${e.loam_omitted.toLocaleString('en')} characters, left out` });
    else if (e.type === 'loam_cut') out.push({ kind: 'note', text: `Cut here: the transcript passed ${e.at.toLocaleString('en')} characters` });
    else if (e.type === 'assistant') {
      for (const b of e.message?.content ?? []) {
        if (b?.type === 'text' && b.text.trim()) out.push({ kind: 'agent', text: b.text.trim() });
        if (b?.type === 'tool_use') out.push({ kind: 'call', text: `${b.name} ${clipped(shown(b.input), 300)}` });
      }
    } else if (e.type === 'user') {
      for (const b of e.message?.content ?? []) {
        if (b?.type === 'tool_result') out.push({ kind: b.is_error ? 'error' : 'answer', text: clipped(result(b.content), 500) });
      }
    } else if (e.type === 'result') out.push({ kind: e.is_error ? 'error' : 'note', text: `Ended: ${e.subtype}${e.errors?.length ? `, ${e.errors.join('; ')}` : ''}` });
    else if (e.type === 'text' && e.part?.text?.trim()) out.push({ kind: 'agent', text: e.part.text.trim() });
    else if (e.type === 'tool_use' && e.part) {
      const st = e.part.state ?? {};
      out.push({ kind: 'call', text: `${e.part.tool} ${clipped(shown(st.input ?? {}), 300)}` });
      out.push(st.status === 'error' ? { kind: 'error', text: clipped(shown(st.error), 500) } : { kind: 'answer', text: clipped(shown(st.output ?? ''), 500) });
    } else if (e.type === 'error' && typeof e.message === 'string' && !e.error) out.push({ kind: 'note', text: e.message }); // Codex's: a retry or a notice, not a failure
    else if (e.type === 'error') out.push({ kind: 'error', text: shown(e.error?.data?.message ?? e.error?.name ?? 'error') });
    else if (e.type === 'turn.failed') out.push({ kind: 'error', text: shown(e.error?.message ?? 'the turn failed') });
    else if (e.type === 'item.completed' && e.item) codexItem(e.item);
  };
  const codexItem = (i: any) => { // Codex's exec --json
    if (i.type === 'agent_message' && i.text.trim()) out.push({ kind: 'agent', text: i.text.trim() });
    else if (i.type === 'mcp_tool_call') {
      out.push({ kind: 'call', text: `mcp__${i.server}__${i.tool} ${clipped(shown(i.arguments ?? {}), 300)}` });
      out.push(i.error || i.status === 'failed' ? { kind: 'error', text: clipped(shown(i.error?.message ?? i.error ?? 'failed'), 500) }
        : { kind: 'answer', text: clipped(result(i.result?.content), 500) });
    } else if (i.type === 'command_execution') {
      out.push({ kind: 'call', text: `exec_command ${clipped(i.command, 300)}` });
      out.push({ kind: i.status === 'completed' ? 'answer' : 'error', text: clipped(i.aggregated_output ?? '', 500) });
    } else if (i.type === 'file_change') {
      out.push({ kind: 'call', text: `apply_patch ${clipped(i.changes.map((c: any) => `${c.kind} ${c.path}`).join(', '), 300)}` });
      if (i.status !== 'completed') out.push({ kind: 'error', text: i.status });
    } else if (i.type === 'web_search') out.push({ kind: 'call', text: `web_search ${clipped(shown(i.query ?? ''), 300)}` });
  };
  for (const raw of content.split('\n')) {
    if (!raw.trim()) continue;
    const before = out.length;
    try {
      event(JSON.parse(raw) ?? {});
    } catch {
      out.length = before;
      out.push({ kind: 'note', text: clipped(raw, 500) });
    }
  }
  return out;
}

/** When an assigned goal reaches its agent's inbox, for its badge ("@assistant · 14:00"): "14:00" today, "22 Oct
 *  14:00" on another day, '' once it has or when it arrives at once. Never before its time (loam/inbox.py due_at):
 *  a goal with a start time at that time, one without when its period starts ("21 Oct", "W44"); one without a date
 *  at once. `now` is "YYYY-MM-DD HH:MM" in loam's timezone, which the goal's date and time are in. */
export function pickupLabel(goal: { horizon: Horizon | null; period_start: string | null; start_time: string | null }, now: string): string {
  const day = goal.period_start;
  if (!day || !goal.horizon) return '';
  if (`${day} ${goal.start_time ?? '00:00'}` <= now) return '';
  if (!goal.start_time) return shortPeriod(goal.horizon, day);
  return day === now.slice(0, 10) ? goal.start_time : `${dayLabel(day, now.slice(0, 10))}, ${goal.start_time}`;
}

export const access = (s: Scope[]) => {
  const reads = s.includes('read') ? 'Read' : s.includes('assigned') ? 'Read assigned goals' : '';
  const base = reads && s.includes('write') ? `${reads} and write` : reads ? `${reads} only` : 'Write only';
  return [base, s.includes('calendar') && 'calendar', s.includes('contacts') && 'contacts', s.includes('reading') && 'reading'].filter(Boolean).join(' · ');
};

// The scopes that read one of loam's own sources, by its key in OwnLevels, and how loam names them (loam/agents.py).
const SCOPE_SOURCES = [['read', 'goals', 'all goals'], ['contacts', 'contacts', 'contacts'], ['reading', 'reading', 'your reading library']] as const;

/** The sources above standard these scopes read, as loam names them (loam/agents.py, which this mirrors so
 *  the warning shows before you save): each that reads one of loam's own above standard. A run that read any of it
 *  sends only to you. */
export const privateSources = (s: Scope[], own: OwnLevels = OWN_START): string[] =>
  SCOPE_SOURCES.filter(([scope, source]) => s.includes(scope) && own[source] !== 'standard').map(([, , why]) => why);

/** What the agent reads above standard, as loam says it (loam/agents.py): those sources, then each account, vault
 *  and repository above standard its grants let it read, with its level. Empty: nothing. */
export const restrictedBy = (s: Scope[], privateAccounts: Levelled[] = [], privateVaults: Levelled[] = [], privateRepos: Levelled[] = [],
  own: OwnLevels = OWN_START): string[] =>
  [...privateSources(s, own), ...privateAccounts.map((a) => `${a.name}, a ${a.level} account`), ...privateVaults.map((v) => `${v.name}, a ${v.level} vault`),
    ...privateRepos.map((r) => `${r.name}, a ${r.level} repository`)];

/** What reading data above standard means for the agent, in a sentence; '' when it reads none. `privateAccounts`:
 *  the accounts above standard its grants let it read, as loam counts them too (loam/agents.py). */
export function restriction(name: string, s: Scope[], privateAccounts: Levelled[] = [], privateVaults: Levelled[] = [], privateRepos: Levelled[] = [],
  own: OwnLevels = OWN_START): string {
  return readingNote(name, restrictedBy(s, privateAccounts, privateVaults, privateRepos, own));
}

/** What reading `why` (what an agent reads above standard, in loam's words) means for the agent, in a sentence; ''
 *  when it reads none. */
export function readingNote(name: string, why: string[]): string {
  if (!why.length) return '';
  const who = name.trim();
  return `${who || 'This agent'} reads ${why.join(' and ')}. A run that has read any of it sends only to you, on every channel, and`
    + ` assigns goals to, mentions and replies to only agents cleared for what it read; so does ${who || 'its'}${who ? '’s' : ''} own token outside a run.`;
}

// --- vault grants ----------------------------------------------------------------------------------------------

/** The vaults above standard these grants let the agent read, with their level (loam/agents.py). */
export const privateVaults = (grants: VaultGrant[], vaults: Pick<VaultTarget, 'id' | 'name' | 'source_level'>[]): Levelled[] =>
  vaults.filter((v) => v.source_level !== 'standard' && grants.some((g) => g.vault_id === v.id)).map((v) => ({ name: v.name, level: v.source_level }));

/** Your profile, when the agent gets it (loam/agents.py reach): cleared for its read level, once there's one (a USER.md
 *  with text, or memory on). It counts toward the level it reads at, never toward its clearance: it follows from it. */
export const profileNeed = (own: OwnLevels, clearance: SourceLevel, held: boolean): Levelled[] =>
  (held && !aboveClearance(own.profile_read, clearance) ? [{ name: 'Your profile', level: own.profile_read }] : []);

/** The level a definition reads at (ADR 0066): the highest of what it reads (`clearanceNeeds`), `standard` for none. */
export const definitionLevel = (needs: Levelled[]): SourceLevel =>
  needs.reduce<SourceLevel>((top, n) => (aboveClearance(n.level, top) ? n.level : top), 'standard');

/** Whether the agent's writes to this vault are refused once it has read what it may (loam/notes.py check_level,
 *  ADR 0066): it may write there (its grant and the vault's permission), and the level it reads at (`definitionLevel`)
 *  is above the vault's. A run is refused there from its first read above the vault's level, never before (its level is
 *  what it actually read); its own token outside a run always, as it acts at that level. */
export const writeRefused = (at: SourceLevel, level: VaultLevel | '' | undefined, v: Pick<VaultTarget, 'source_level' | 'level'>): boolean =>
  level === 'write' && v.level === 'write' && aboveClearance(at, v.source_level);

/** The vault grants with one vault's set to `level` ('' removes it), in loam's order. */
export const withVaultGrant = (grants: VaultGrant[], vaultId: number, level: VaultLevel | ''): VaultGrant[] =>
  [...grants.filter((g) => g.vault_id !== vaultId), ...(level ? [{ vault_id: vaultId, level }] : [])].sort((a, b) => a.vault_id - b.vault_id);

// --- GitHub grants ---------------------------------------------------------------------------------------------

/** The repositories these grants reach: those switched on that a grant names, or every one of its account's
 *  (loam/agents.py github_reach). */
export const githubReach = (grants: GitHubGrant[], repos: GitHubRepo[]): GitHubRepo[] =>
  repos.filter((r) => grants.some((g) => g.account_id === r.account_id && (g.repos === null || g.repos.includes(r.id))));

/** Those that aren't public, with their level, restricted or private (loam/agents.py). */
export const privateRepos = (grants: GitHubGrant[], repos: GitHubRepo[]): Levelled[] =>
  githubReach(grants, repos).filter((r) => r.level !== 'standard').map((r) => ({ name: r.name, level: r.level }));

/** The GitHub grants with one account's replaced by `g` (null: removed), in loam's order. */
export const withGitHubGrant = (grants: GitHubGrant[], accountId: number, g: GitHubGrant | null): GitHubGrant[] =>
  [...grants.filter((x) => x.account_id !== accountId), ...(g ? [g] : [])].sort((a, b) => a.account_id - b.account_id);

/** The grant with one repository ticked or not, in loam's order. None ticked stays none: Save says to pick one. */
export function withRepo(g: GitHubGrant, repo: number, on: boolean): GitHubGrant {
  const chosen = new Set(g.repos ?? []);
  if (on) chosen.add(repo);
  else chosen.delete(repo);
  return { ...g, repos: [...chosen].sort((p, q) => p - q) };
}

/** A GitHub grant in a few words: "every repository", or the repositories it names. */
export const githubText = (g: GitHubGrant, repos: GitHubRepo[]): string =>
  (g.repos === null ? 'every repository' : repos.filter((r) => g.repos!.includes(r.id)).map((r) => r.name).join(', ') || `${g.repos.length} repositories`);

/** What the Access tab says of a repository an `act` grant reaches (ADR 0066, loam/github_act.py's level rule): the
 *  definition's level (`definitionLevel`) is above the repository's, so a run acts there only until it reads something
 *  above it, and its own token outside a run never does (`writeRefused`'s rule); '' otherwise. */
export const actNote = (at: SourceLevel, grant: GitHubGrant | undefined, repo: GitHubRepo): string =>
  (grant?.level === 'act' && aboveClearance(at, repo.level)
    ? `It reads ${at} data, and ${repo.name} is ${repo.level}: a run acts there only until it reads something above ${repo.level}` : '');

// --- grants ------------------------------------------------------------------------------------------------

export const LEVELS: Level[] = ['read', 'draft', 'send'];
/** The part of a gateway account a grant is judged against. */
export type GrantTarget = {
  id: number; name: string; type: 'yours' | 'agent' | 'shared'; agent_id: number | null; ceiling: Level;
  level: SourceLevel; enabled: boolean; resources: { id: number; name: string }[];
};

/** What a grant of `level` lets the agent do on the account, as loam decides it (loam/agents.py grant_level): the
 *  lower of the grant and the account's ceiling; nothing on an account that belongs to another agent. */
export function grantLevel(a: Pick<GrantTarget, 'type' | 'agent_id' | 'ceiling'>, agentId: number | null, level: Level): Level | null {
  if (a.type === 'agent' && a.agent_id !== agentId) return null;
  return LEVELS[Math.min(LEVELS.indexOf(level), LEVELS.indexOf(a.ceiling))];
}

/** The accounts above standard these grants let the agent read, with their level (loam/agents.py). */
export const privateAccounts = (grants: Grant[], accounts: GrantTarget[], agentId: number | null): Levelled[] =>
  accounts.filter((a) => a.level !== 'standard' && grants.some((g) => g.account_id === a.id && grantLevel(a, agentId, g.level)))
    .map((a) => ({ name: a.name, level: a.level }));

/** The grants with one account's grant replaced by `g` (null: removed), in loam's order: how the Access tab and the
 *  Access grid change a grant, so an unchanged set compares equal to the saved one. */
export const withGrant = (grants: Grant[], accountId: number, g: Grant | null): Grant[] =>
  [...grants.filter((x) => x.account_id !== accountId), ...(g ? [g] : [])].sort((a, b) => a.account_id - b.account_id);

/** One account's grant set to `level` ('': none), keeping the resources it was narrowed to. */
export const atLevel = (accountId: number, level: Level | '', was?: Grant | null): Grant | null =>
  (level ? { account_id: accountId, level, resources: was?.resources ?? null } : null);

/** The grant with one resource ticked or not; none ticked is the whole account (null). */
export function withResource(g: Grant, resource: number, on: boolean): Grant {
  const chosen = new Set(g.resources ?? []);
  if (on) chosen.add(resource);
  else chosen.delete(resource);
  return { ...g, resources: chosen.size ? [...chosen].sort((p, q) => p - q) : null };
}

/** A grant in a word or two, as the Access grid's cell shows it: "read", "send: Inbox, Follow-up"; '' for none. */
export function grantText(g: Grant | null | undefined, a: Pick<GrantTarget, 'resources'>): string {
  if (!g) return '';
  const only = a.resources.filter((r) => g.resources?.includes(r.id)).map((r) => r.name);
  return only.length ? `${g.level}: ${only.join(', ')}` : g.level;
}

/** What these grants would mean for the agent, before you save them: the Access tab's restriction warning, word for
 *  word (restriction over privateAccounts), so the Access grid and the agent page can't disagree. '' when it reads
 *  nothing private. */
export const consequence = (agent: { id: number; name: string; scopes: Scope[] }, grants: Grant[], accounts: GrantTarget[]): string =>
  restriction(agent.name, agent.scopes, privateAccounts(grants, accounts, agent.id));

/** Why the saved agent can't be exported to your Mac, as loam refuses it (403 export_refused); '' when it can.
 *  Every agent that reads above standard is refused: `why` is restrictedBy (all goals, contacts, an account above
 *  standard it reads). */
export const exportBlock = (name: string, why: string[], clearance: SourceLevel = 'standard'): string => (clearance !== 'standard'
  ? `${name}’s clearance is ${clearance}, so it runs only in the runner, where it can reach nothing but loam and its model provider: it can’t be exported to your Mac.`
  : why.length
    ? `${name} reads ${why.join(' and ')}, so it runs only in the runner, where it can reach nothing but loam and its model provider: it can’t be exported to your Mac.`
    : '');

// --- versions (every change is a version, with a diff of its soul and policy) ------------------------------------

export type DiffLine = { op: ' ' | '-' | '+'; text: string };

/** A line diff of two texts (longest common subsequence), with only `context` unchanged lines kept around each change
 *  and a `…` line where unchanged ones are left out. Empty when they're equal. */
export function lineDiff(before: string, after: string, context = 1): DiffLine[] {
  const a = before.split('\n');
  const b = after.split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const x = a.slice(start, a.length - end);
  const y = b.slice(start, b.length - end);
  // lcs[i][j]: the longest common subsequence of x[i:] and y[j:]
  const lcs = Array.from({ length: x.length + 1 }, () => new Array<number>(y.length + 1).fill(0));
  for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--) lcs[i][j] = x[i] === y[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const middle: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < x.length || j < y.length) {
    if (i < x.length && j < y.length && x[i] === y[j]) { middle.push({ op: ' ', text: x[i] }); i++; j++; }
    else if (i < x.length && (j >= y.length || lcs[i + 1][j] >= lcs[i][j + 1])) middle.push({ op: '-', text: x[i++] });
    else middle.push({ op: '+', text: y[j++] });
  }
  const all: DiffLine[] = [...a.slice(0, start).map((text) => ({ op: ' ' as const, text })), ...middle,
    ...a.slice(a.length - end).map((text) => ({ op: ' ' as const, text }))];
  if (!all.some((l) => l.op !== ' ')) return [];
  const near = (k: number) => all.slice(Math.max(0, k - context), k + context + 1).some((l) => l.op !== ' ');
  const out: DiffLine[] = [];
  all.forEach((l, k) => {
    if (l.op !== ' ' || near(k)) out.push(l);
    else if (out.at(-1)?.text !== '…' || out.at(-1)?.op !== ' ') out.push({ op: ' ', text: '…' });
  });
  return out;
}

export type Change = { label: string; before: string; after: string };

/** What changed from one version to the next, field by field in plain words, the soul apart (lineDiff). A field the
 *  older version predates shows as "—". `accounts` names the grants' accounts. */
export function versionChanges(older: Version, newer: Version, accounts: { id: number; name: string }[] = [], vaults: { id: number; name: string }[] = [],
  skills: { id: number; name: string }[] = [], github: { accounts: { id: number; name: string }[]; repos: GitHubRepo[] } = { accounts: [], repos: [] }): Change[] {
  const tools = (t?: Tool[]) => (t === undefined ? '—' : TOOLS.filter(([k]) => t.includes(k)).map(([, l]) => l).join(', ') || 'none');
  const grants = (g?: Grant[]) => (g === undefined ? '—' : g.map((x) => `${accounts.find((a) => a.id === x.account_id)?.name ?? `account ${x.account_id}`}: ${x.level}${x.resources ? ' (some)' : ''}`).join(', ') || 'none');
  const notes = (g?: VaultGrant[]) => (g === undefined ? '—' : g.map((x) => `${vaults.find((v) => v.id === x.vault_id)?.name ?? `vault ${x.vault_id}`}: ${x.level}`).join(', ') || 'none');
  const plain = (v: unknown, none = '') => (v === undefined ? '—' : v === '' || v === null ? none : String(v));
  const named = (ids?: number[]) => (ids === undefined ? '—' : ids.map((id) => skills.find((s) => s.id === id)?.name ?? `skill ${id} (deleted)`).join(', ') || 'none');
  const hub = (g?: GitHubGrant[]) => (g === undefined ? '—' : g.map((x) => `${github.accounts.find((a) => a.id === x.account_id)?.name ?? `account ${x.account_id}`}:`
    + ` ${x.level === 'act' ? 'read and act on' : 'read'} ${githubText(x, github.repos)}`).join(', ') || 'none');
  const fields: [string, (v: Version) => string][] = [
    ['Name', (v) => v.name], ['Description', (v) => plain(v.description, 'none')],
    ['Runtime', (v) => RUNTIMES.find(([r]) => r === v.runtime)?.[1] ?? v.runtime], ['Runs on', (v) => RUNS_ON.find((o) => o.kind === runsOn(v))!.label],
    ['Model', (v) => plain(v.model, 'the runtime’s default')],
    ['loam access', (v) => access(v.scopes)], ['Channels', (v) => grants(v.grants)], ['Vaults', (v) => notes(v.vault_grants)], ['GitHub', (v) => hub(v.github_grants)],
    ['Messages per hour', (v) => plain(v.max_sends_per_hour)],
    ['Built-in tools', (v) => tools(v.builtin_tools)], ['Skills', (v) => named(v.skills)],
    ['Runs per day', (v) => plain(v.max_runs_per_day)], ['Chat turns per day', (v) => plain(v.max_chats_per_day)], ['Cost per run', (v) => (v.max_cost_usd === undefined ? '—' : v.max_cost_usd ? `$${v.max_cost_usd}` : 'no limit')],
    ['Transcripts', (v) => (v.keep_transcripts === undefined ? '—' : v.keep_transcripts ? 'kept' : 'not kept')],
    ['Memory', (v) => (v.keep_memories === undefined ? '—' : v.keep_memories ? 'kept' : 'not kept')],
  ];
  return fields.map(([label, show]) => ({ label, before: show(older), after: show(newer) })).filter((c) => c.before !== c.after);
}

// --- the agent page's draft -----------------------------------------------------------------------------------------

/** The agent page's form: one draft for Profile and Access, saved together as one version. `reads` is
 *  nothing, its assigned goals, or all goals. */
export type AgentForm = {
  name: string; description: string; runtime: Runtime; provider: string; model: string; reads: '' | 'assigned' | 'read'; write: boolean;
  calendar: boolean; contacts: boolean; reading: boolean; soul: string; tools: Tool[]; maxRuns: number; grants: Grant[]; maxSends: number;
  maxCost: number; keep: boolean; vaultGrants: VaultGrant[]; maxChats: number; skills: number[]; githubGrants: GitHubGrant[]; memories: boolean;
  clearance: SourceLevel;
};

/** The form for an agent as saved, or a new one's, at 20 runs a day. A new agent reads only the goals you give it and
 *  reports back on them: the narrowest an agent can be, at standard; anything more is a choice you make. */
export function formOf(a?: Definition): AgentForm {
  if (!a) {
    return { name: '', description: '', runtime: 'claude-code', provider: '', model: '', reads: 'assigned', write: true, calendar: false, contacts: false, reading: false,
      soul: '', tools: [], maxRuns: 20, grants: [], maxSends: 10, maxCost: 0, keep: false, vaultGrants: [], maxChats: 100, skills: [], githubGrants: [],
      memories: true, clearance: NEW_AGENT };
  }
  return {
    name: a.name, description: a.description, runtime: a.runtime, provider: a.provider ?? '', model: a.model,
    reads: a.scopes.includes('read') ? 'read' : a.scopes.includes('assigned') ? 'assigned' : '',
    write: a.scopes.includes('write'), calendar: a.scopes.includes('calendar'), contacts: a.scopes.includes('contacts'), reading: a.scopes.includes('reading'),
    soul: a.soul_md, tools: [...a.builtin_tools], maxRuns: a.max_runs_per_day,
    grants: a.grants.map((g) => ({ ...g })), maxSends: a.max_sends_per_hour, maxCost: a.max_cost_usd,
    keep: a.keep_transcripts, vaultGrants: (a.vault_grants ?? []).map((g) => ({ ...g })), maxChats: a.max_chats_per_day ?? 100,
    skills: [...(a.skills ?? [])], githubGrants: (a.github_grants ?? []).map((g) => ({ ...g, repos: g.repos && [...g.repos] })),
    memories: a.keep_memories ?? true, clearance: a.clearance ?? NEW_AGENT,
  };
}

/** The scopes a form asks for: Calendar events only with Write, Contacts only with Read all goals, Reading with either. */
export const scopesOf = (f: AgentForm): Scope[] =>
  [f.reads, f.write && 'write', f.write && f.calendar && 'calendar', f.reads === 'read' && f.contacts && 'contacts',
    (f.reads || f.write) && f.reading && 'reading'].filter(Boolean) as Scope[];

/** The definition a form saves, in loam's canonical order, so an unchanged form equals the saved agent. */
export const definitionOf = (f: AgentForm): Definition => ({
  name: f.name.trim(), description: f.description.trim(), soul_md: f.soul, runtime: f.runtime, provider: f.provider, model: f.model.trim(), scopes: scopesOf(f),
  builtin_tools: [...f.tools].sort(), max_runs_per_day: f.maxRuns,
  grants: [...f.grants].sort((a, b) => a.account_id - b.account_id), max_sends_per_hour: f.maxSends, max_cost_usd: f.maxCost || 0,
  keep_transcripts: f.keep, vault_grants: [...f.vaultGrants].sort((a, b) => a.vault_id - b.vault_id), max_chats_per_day: f.maxChats,
  skills: [...new Set(f.skills)].sort((a, b) => a - b), github_grants: [...f.githubGrants].sort((a, b) => a.account_id - b.account_id),
  keep_memories: f.memories, clearance: f.clearance,
});

const TAB_FIELDS: Record<'profile' | 'access', (keyof Definition)[]> = {
  profile: ['name', 'description', 'runtime', 'provider', 'model', 'soul_md'],
  access: ['scopes', 'grants', 'vault_grants', 'github_grants', 'max_sends_per_hour', 'builtin_tools', 'skills', 'max_runs_per_day', 'max_chats_per_day',
    'max_cost_usd', 'keep_transcripts', 'keep_memories', 'clearance'],
};

/** The tabs whose part of the form differs from the saved agent: each gets a dot, and any makes the page dirty. */
export function dirtyTabs(f: AgentForm, saved: Definition): ('profile' | 'access')[] {
  const d = definitionOf(f);
  return (Object.keys(TAB_FIELDS) as (keyof typeof TAB_FIELDS)[])
    .filter((tab) => TAB_FIELDS[tab].some((k) => JSON.stringify(d[k]) !== JSON.stringify(saved[k])));
}

/** What else decides an agent's level (GET /levels/reach, loam/agents.py reach and needs): each visible calendar, whose
 *  events all goals reads, and whether there's a profile to hand an agent cleared for its read level. */
export type LevelReach = { calendars: Levelled[]; profile_held: boolean };
export const NO_REACH: LevelReach = { calendars: [], profile_held: false };

/** What a definition reads, each with its level (loam/agents.py needs, which this mirrors): its scopes that read one of
 *  loam's own and, with all goals, each visible calendar, then each account, vault and repository its grants reach,
 *  those above its clearance too. */
export function clearanceNeeds(d: Pick<Definition, 'scopes' | 'grants'> & { vault_grants?: VaultGrant[]; github_grants?: GitHubGrant[] },
  data: { accounts: GrantTarget[]; vaults: Pick<VaultTarget, 'id' | 'name' | 'source_level'>[]; repos: GitHubRepo[]; own: OwnLevels; calendars?: Levelled[] },
  agentId: number | null): Levelled[] {
  const scopes = [...SCOPE_SOURCES.filter(([scope]) => d.scopes.includes(scope)).map(([, source, why]) => ({ name: why[0].toUpperCase() + why.slice(1), level: data.own[source] })),
    ...(d.scopes.includes('read') ? (data.calendars ?? []).map((c) => ({ name: `${c.name}, a calendar`, level: c.level })) : [])];
  const accounts = d.grants.flatMap((g) => {
    const a = data.accounts.find((x) => x.id === g.account_id);
    return a && grantLevel(a, agentId, g.level) ? [{ name: `${a.name}, an account`, level: a.level }] : [];
  });
  const vaults = (d.vault_grants ?? []).flatMap((g) => {
    const v = data.vaults.find((x) => x.id === g.vault_id);
    return v ? [{ name: `${v.name}, a vault`, level: v.source_level }] : [];
  });
  return [...scopes, ...accounts, ...vaults, ...githubReach(d.github_grants ?? [], data.repos).map((r) => ({ name: `${r.name}, a repository`, level: r.level }))];
}

type Saved = Pick<Agent, 'id' | 'scopes' | 'grants' | 'vault_grants' | 'github_grants' | 'clearance'>;
type SavedData = { accounts: GrantTarget[]; vaults: Pick<VaultTarget, 'id' | 'name' | 'source_level'>[]; repos: GitHubRepo[]; own: OwnLevels };

/** What a saved agent reads above standard, each in loam's words with its level (loam/agents.py reach, which this
 *  mirrors): its live scopes on loam's own sources, with a live all goals each calendar, then each account, vault and
 *  repository its grants reach, and your profile once there's one for an agent cleared for it. Never a source above
 *  its clearance: that one is dormant and reads nothing, and a dormant all goals reads no calendar either. */
function reachOf(agent: Saved, data: SavedData, reach: LevelReach): Levelled[] {
  const within = (level: SourceLevel) => !aboveClearance(level, agent.clearance);
  const live = SCOPE_SOURCES.filter(([scope, source]) => agent.scopes.includes(scope) && within(data.own[source]));
  const levelled = (what: string) => (l: Levelled) => ({ name: `${l.name}, a ${l.level} ${what}`, level: l.level });
  return [...live.filter(([, source]) => data.own[source] !== 'standard').map(([, source, why]) => ({ name: why, level: data.own[source] })),
    ...(live.some(([scope]) => scope === 'read') ? reach.calendars.filter((c) => c.level !== 'standard' && within(c.level)).map(levelled('calendar')) : []),
    ...privateAccounts(agent.grants, data.accounts, agent.id).filter((a) => within(a.level)).map(levelled('account')),
    ...privateVaults(agent.vault_grants ?? [], data.vaults).filter((v) => within(v.level)).map(levelled('vault')),
    ...privateRepos(agent.github_grants ?? [], data.repos).filter((r) => within(r.level)).map(levelled('repository')),
    ...profileNeed(data.own, agent.clearance, reach.profile_held).filter((n) => n.level !== 'standard').map((n) => ({ name: 'your profile', level: n.level }))];
}

/** The level a saved agent reads at, as loam's `reach` counts it (`reachOf`). Who can see what marks it with this
 *  ("Reads restricted data"). */
export const readsAt = (agent: Saved, data: SavedData, reach: LevelReach): SourceLevel => definitionLevel(reachOf(agent, data, reach));

/** What that mark counts, in loam's words (`reachOf`): Who can see what's tooltip says it (`readingNote`), so it names
 *  something whenever the mark shows. */
export const readsAbove = (agent: Saved, data: SavedData, reach: LevelReach): string[] => reachOf(agent, data, reach).map((n) => n.name);

/** Why a definition can't be saved at its clearance, as loam refuses it (loam/agents.py check_clearance, 422), or ''. */
export const clearanceProblem = (name: string, clearance: SourceLevel, needs: Levelled[]): string => {
  const over = needs.find((n) => aboveClearance(n.level, clearance));
  return over ? `${over.name} is ${over.level}, above ${name.trim() || 'its'}’s clearance (${clearance}): raise its clearance (Access)` : '';
};

/** Why the form can't be saved yet, or '' when it can. Reading only its own goals needs Write, to report back. */
export function formProblem(f: AgentForm): string {
  if (!f.name.trim()) return 'It needs a name (Profile)';
  if (f.reads !== 'read' && !f.write) return f.reads === 'assigned' ? 'Reading only its own goals needs Write, to report back (Access)' : 'Give it Read all goals or Write (Access)';
  if (f.githubGrants.some((g) => g.repos?.length === 0)) return 'Pick a repository on each GitHub account it reads only some of (Access)';
  if (f.runtime === 'codex') return codexProblem(f.tools, f.skills.length > 0);
  return '';
}

/** Why Codex can't run an agent with these tools (and skills), as loam refuses it (loam/agents.py codex_refused):
 *  Codex reads files and skills only with its shell and has no web fetch, so a grant it could only give by widening it
 *  is refused, never widened. '' when it can. */
export function codexProblem(tools: Tool[], skilled: boolean): string {
  if (tools.includes('webfetch')) return 'Codex has no web fetch tool: untick Web fetch for a Codex agent (Access)';
  if (tools.includes('edit') !== tools.includes('write')) return 'Codex edits and writes files with one tool: tick both Edit and Write files, or neither (Access)';
  const shell = tools.includes('bash');
  if (!shell && (['read', 'glob', 'grep'] as Tool[]).some((t) => tools.includes(t))) return 'Codex reads, finds and searches files only with its shell: tick Shell too, or untick Read, Find and Search files (Access)';
  if (!shell && skilled) return 'Codex opens a skill’s SKILL.md with its shell: tick Shell too, or take its skills away (Access)';
  return '';
}

/** The agent page's Skills section, from the draft: the assigned skills' total size, the note for those with
 *  files besides SKILL.md on an agent without Read files or Shell, which can't open them (the runtime loads SKILL.md
 *  itself), and the one for those with scripts on an agent without bash, which can't run them. A skill assigned
 *  but deleted since is left out: loam drops it when the agent is saved. */
export function skillsNote(assigned: number[], skills: SkillTarget[], tools: Tool[]): { size: number; needRead: string[]; needBash: string[] } {
  const mine = skills.filter((s) => assigned.includes(s.id));
  return { size: mine.reduce((n, s) => n + s.size, 0), needRead: tools.includes('read') || tools.includes('bash') ? [] : mine.filter((s) => s.file_count > 1).map((s) => s.name),
    needBash: tools.includes('bash') ? [] : mine.filter((s) => s.has_scripts).map((s) => s.name) };
}

const list = (xs: string[]) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}`);

/** "What assistant can do", in two to four plain lines, from the draft: loam data, channels, who it may send to, and
 *  its built-in tools. A line it has nothing for is left out, except loam data and tools, which always say. */
export function capabilities(d: Pick<Definition, 'scopes' | 'grants' | 'builtin_tools'> & { vault_grants?: VaultGrant[]; github_grants?: GitHubGrant[] },
  accounts: GrantTarget[], agentId: number | null, vaults: VaultTarget[] = [], github: { accounts: GitHubAccount[]; repos: GitHubRepo[] } = { accounts: [], repos: [] },
  needs?: Levelled[]): string[] {
  const s = d.scopes;
  const reads = s.includes('read') ? `Reads all goals${s.includes('contacts') ? ' and contacts' : ''}`
    : s.includes('assigned') ? 'Reads only its own goals and those it’s mentioned on' : 'Reads none of your goals';
  const writes = s.includes('write') ? `writes ${list(['goals', ...(s.includes('calendar') ? ['calendar events'] : []), ...(s.includes('contacts') ? ['contacts'] : [])])}` : 'writes nothing';
  const lines = [`${reads} · ${writes}${s.includes('reading') ? ' · reads your library' : ''}`];

  const VERB: Record<Level, string> = { send: 'sends through', draft: 'drafts to', read: 'reads' };
  const reach = d.grants.flatMap((g) => {
    const a = accounts.find((x) => x.id === g.account_id);
    const level = a && grantLevel(a, agentId, g.level);
    if (!a || !level) return [];
    const only = g.resources?.length ? `: ${a.resources.filter((r) => g.resources!.includes(r.id)).map((r) => r.name).join(', ')}` : '';
    return [{ level, text: `${VERB[level]} ${a.name} (${level}${only})${a.enabled ? '' : ', switched off'}` }];
  }).sort((p, q) => LEVELS.indexOf(q.level) - LEVELS.indexOf(p.level));
  if (reach.length) lines.push(reach.map((r) => r.text).join(' · ').replace(/^./, (c) => c.toUpperCase()));
  const vaultGrants = d.vault_grants ?? [];
  const githubGrants = d.github_grants ?? [];
  // `needs`: what the Access tab knows it reads, by your levels, calendars and profile (AgentAccess); without it, loam's
  // own at what they start at (OWN_START).
  const at = definitionLevel(needs ?? [...SCOPE_SOURCES.filter(([scope]) => s.includes(scope)).map(([, source, why]) => ({ name: why, level: OWN_START[source] })),
    ...privateAccounts(d.grants, accounts, agentId), ...privateVaults(vaultGrants, vaults), ...privateRepos(githubGrants, github.repos)]);
  const notes = vaultGrants.flatMap((g) => {
    const v = vaults.find((x) => x.id === g.vault_id);
    if (!v) return [];
    if (writeRefused(at, g.level, v)) return [`reads the notes in ${v.name} (can’t write there: it reads ${at} data)`];
    return [`${g.level === 'write' && v.level === 'write' ? 'reads and writes' : 'reads'} the notes in ${v.name}`];
  });
  if (notes.length) lines.push(notes.join(' · ').replace(/^./, (c) => c.toUpperCase()));
  const hub = githubGrants.flatMap((g) => {
    const a = github.accounts.find((x) => x.id === g.account_id);
    return a ? [`${a.name} (${githubText(g, github.repos)}${g.level === 'act' ? '; writes there as you, each once you allow it' : ''})${a.enabled ? '' : ', switched off'}`] : [];
  });
  if (hub.length) lines.push(`Reads GitHub: ${hub.join(' · ')}`);

  if (at !== 'standard') {
    lines.push(`Can only send to you, because it reads ${at} data`);
  } else if (reach.some((r) => r.level === 'send')) lines.push('Sends to you and its allowlist; anything else waits for your approval');

  const tools = TOOLS.filter(([t]) => d.builtin_tools.includes(t)).map(([, label]) => label);
  lines.push(tools.length ? `${tools.join(', ')} during runs` : 'No built-in tools during runs, only loam’s own');
  return lines;
}

// '@' then a letter, then letters, digits, '_' or '-'; not after a word character, so a@b.ch is an address.
// '@' then a digit is a time (@9:30), which splitTime reads.
const MENTION = /(?<![\p{L}\p{N}_])@(\p{L}[\p{L}\p{N}_-]*)/gu;

/** Typed text with its assignee pulled out: the first `@name` that is an agent's name (any case) leaves
 *  the title, with one adjacent space, and that agent comes back (its id is what gets stored). Every other
 *  `@word` stays as typed. Text that is nothing but the name comes back whole: a goal needs a title. */
export function pullAssignee<A extends { name: string }>(text: string, agents: A[]): { title: string; assignee: A | null } {
  for (const m of text.matchAll(MENTION)) {
    const assignee = agents.find((a) => a.name.toLowerCase() === m[1].toLowerCase());
    if (!assignee) continue;
    let start = m.index;
    let end = start + m[0].length;
    if (start > 0 && /[ \t]/.test(text[start - 1])) start -= 1;
    else if (/[ \t]/.test(text[end] ?? '')) end += 1;
    const title = (text.slice(0, start) + text.slice(end)).trim();
    return title ? { title, assignee } : { title: text, assignee: null };
  }
  return { title: text, assignee: null };
}
