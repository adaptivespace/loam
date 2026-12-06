// Your Inbox as one list (docs/UI.md, Inbox): everything that waits for you, in four kinds. Approve: what the
// gateway held, a message or a GitHub write, and a hook's call for an agent. Needs you: an agent's question (a contact decision, a source a curator
// couldn't place, a lint problem), a job's sources waiting on a level, USER.md's suggestions. Problems: a source that
// needs a look, a write refused for a level. To plan: work a source brought. Approvals first, then the questions,
// the problems and the planning, newest first within each kind.

import type { Review as Contact } from './contacts';
import { reveal, type Draft } from './gateway.svelte';
import type { HookCall } from './hookcalls.svelte';
import type { Integration } from './integrations.svelte';
import type { Held, Review as Question } from './needs.svelte';
import type { Refusal } from './refusals.svelte';
import type { Suggestion } from './suggestions.svelte';
import type { Entry } from './unplanned.svelte';

export type Kind = 'all' | 'approve' | 'needs' | 'problem' | 'plan';
export const KINDS: { kind: Kind; label: string }[] = [
  { kind: 'all', label: 'All' }, { kind: 'approve', label: 'Approve' }, { kind: 'needs', label: 'Needs you' },
  { kind: 'problem', label: 'Problems' }, { kind: 'plan', label: 'To plan' },
];

/** Every list the Inbox shows, as loam last answered. */
export type Lists = {
  drafts: Draft[]; calls: HookCall[]; contacts: Contact[]; questions: Question[]; holds: Held[]; suggestions: Suggestion[]; sources: Integration[];
  refusals: Refusal[]; entries: Entry[];
};

type Item =
  | { kind: 'approve'; type: 'draft'; draft: Draft }
  | { kind: 'approve'; type: 'call'; call: HookCall }
  | { kind: 'needs'; type: 'contact'; review: Contact }
  | { kind: 'needs'; type: 'question'; question: Question }
  | { kind: 'needs'; type: 'hold'; hold: Held }
  | { kind: 'needs'; type: 'suggestions'; suggestions: Suggestion[] }
  | { kind: 'problem'; type: 'source'; source: Integration }
  | { kind: 'problem'; type: 'refusal'; refusal: Refusal }
  | { kind: 'plan'; type: 'plan'; entry: Entry };
/** A row: its key names its list, since each list counts its ids apart (`u12` is entry 12, `c12` contact decision 12). */
export type Row = { key: string; at: string } & Item;

const ORDER: Exclude<Kind, 'all'>[] = ['approve', 'needs', 'problem', 'plan'];

/** Every row of every list, in the Inbox's order. */
export function allRows(l: Lists): Row[] {
  const rows: Row[] = [
    ...l.drafts.map((draft) => ({ key: `a${draft.id}`, at: draft.created_at, kind: 'approve' as const, type: 'draft' as const, draft })),
    ...l.calls.map((call) => ({ key: `k${call.id}`, at: call.created_at, kind: 'approve' as const, type: 'call' as const, call })),
    ...l.contacts.map((review) => ({ key: `c${review.id}`, at: review.created_at, kind: 'needs' as const, type: 'contact' as const, review })),
    ...l.questions.map((question) => ({ key: `q${question.kind}${question.id}`, at: question.at, kind: 'needs' as const, type: 'question' as const, question })),
    ...l.holds.map((hold) => ({ key: `h${hold.kind}:${hold.job}:${hold.vault_id}`, at: '', kind: 'needs' as const, type: 'hold' as const, hold })),
    ...(l.suggestions.length ? [{ key: 's', at: l.suggestions.map((s) => s.created_at).sort().at(-1)!, kind: 'needs' as const, type: 'suggestions' as const, suggestions: l.suggestions }] : []),
    ...l.sources.map((source) => ({ key: `p${source.id}`, at: source.last_run_at ?? source.modified_at, kind: 'problem' as const, type: 'source' as const, source })),
    ...l.refusals.map((refusal) => ({ key: `r${refusal.key}`, at: refusal.at, kind: 'problem' as const, type: 'refusal' as const, refusal })),
    ...l.entries.map((entry) => ({ key: `u${entry.id}`, at: entry.created_at, kind: 'plan' as const, type: 'plan' as const, entry })),
  ];
  const by = (k: Row['kind']) => ORDER.indexOf(k);
  return rows.sort((a, b) => by(a.kind) - by(b.kind) || b.at.localeCompare(a.at) || b.key.localeCompare(a.key, undefined, { numeric: true }));
}

/** The rows of one kind, or all. */
export const rowsOf = (l: Lists, kind: Kind): Row[] => allRows(l).filter((r) => kind === 'all' || r.kind === kind);

/** How many rows of each kind wait, and all of them: the title row's, the chips' and the sidebar's count. */
export function counted(l: Lists): Record<Kind, number> {
  const rows = allRows(l);
  return Object.fromEntries(KINDS.map(({ kind }) => [kind, rows.filter((r) => kind === 'all' || r.kind === kind).length])) as Record<Kind, number>;
}

/** The title row's meta line: "2 to approve · 1 needs you · 3 to plan", the kinds that wait, in the Inbox's order. */
export function waitingLine(n: Record<Kind, number>): string {
  const parts = [
    n.approve && `${n.approve} to approve`, n.needs && `${n.needs} ${n.needs === 1 ? 'needs' : 'need'} you`,
    n.problem && `${n.problem} ${n.problem === 1 ? 'problem' : 'problems'}`, n.plan && `${n.plan} to plan`,
  ].filter(Boolean);
  return parts.length ? parts.join(' · ') : 'Nothing waits for you';
}

/** What an agent wants, in a sentence: "Assistant wants to comment on an issue or a pull request on octo-owner/site#7,
 *  as you"; "Assistant wants to send a message to sam@example.org", each recipient's hidden characters as codes. */
export function wants(d: Draft): string {
  if (d.github) return `${d.agent} wants to ${d.github.words} ${d.github.number === null ? 'in' : 'on'} ${d.to[0]}, as you`;
  return `${d.agent} wants to send ${d.channel === 'email' ? 'an email' : 'a message'} to ${d.to.map(reveal).join(', ')}`;
}

/** What a source that needs you says: why, in its own words where it has them. */
export function sourceTrouble(s: Integration): { title: string; said: string } {
  if (s.last_error) return { title: `${s.name} couldn’t sync`, said: s.last_error };
  if (s.conflicts) {
    return { title: `${s.name}: ${s.conflicts === 1 ? 'a change wasn’t' : `${s.conflicts} changes weren’t`} applied`,
             said: 'It changed somewhere else first. Its log says which, with what loam would have written.' };
  }
  return { title: `${s.name} needs a look`, said: 'Something in its log needs your attention.' };
}
