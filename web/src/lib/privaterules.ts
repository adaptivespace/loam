// Rules that mark mail and calendar events #private (loam/private_rules.py): Settings → Sources lists them, adds
// them for free and asks the 6-digit code to remove one or narrow it (the server says when, lib/freshcode).

export type RuleKind = 'mail' | 'event';
/** A rule as GET /private-rules has it: `source` the folder, label, channel or calendar by name, `integration` its account's. */
export type PrivateRule = {
  id: number; kind: RuleKind; source_id: number | null; keyword: string | null; created_at: string;
  source: string | null; integration_id: number | null; integration: string | null;
};
/** What a rule may name: every account's folders, labels and channels (`mail`), every calendar (`event`). */
export type RuleChoice = { source_id: number; name: string; integration: string };
export type RuleChoices = Record<RuleKind, RuleChoice[]>;
export type RuleDraft = { kind: RuleKind; source_id: number | null; keyword: string };

/** A rule in words, as the list says it. */
export function ruleText(r: Pick<PrivateRule, 'kind' | 'source' | 'integration' | 'keyword'>): string {
  const where = r.source ? `${r.integration} › ${r.source}` : '';
  if (r.kind === 'mail') return `Mail in ${where}, and its copies in other folders`;
  if (!r.keyword) return `Every event in ${where}`;
  return `Events with “${r.keyword}” in the title, ${where ? `in ${where}` : 'in any calendar'}`;
}

/** Why a draft can't be added yet, or null: a mail rule needs its folder; an event rule a calendar, a keyword or both. */
export function draftProblem(d: RuleDraft): string | null {
  if (d.kind === 'mail') return d.source_id === null ? 'Pick a folder, label or channel' : null;
  return d.source_id === null && !d.keyword.trim() ? 'Pick a calendar, type a keyword, or both' : null;
}

/** A draft as POST /private-rules takes it. */
export const bodyOf = (d: RuleDraft) => ({ kind: d.kind, source_id: d.source_id, ...(d.kind === 'event' && d.keyword.trim() ? { keyword: d.keyword.trim() } : {}) });
