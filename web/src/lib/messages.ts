// The message view: a message as GET /ui/api/messages/{id} answers it. Pure, so vitest runs it.

export type ShownMessage = {
  id: number; account_id: number; account: string; channel: string | null; resource: string; from: string; to: string[]; cc: string[];
  date: string | null; provenance: 'owner' | 'known' | 'unknown'; trust: string; attachments: { name: string; size: number }[];
  content: { subject: string | null; snippet: string; body: string | null; truncated: boolean };
  /** A contact's history links it: kept past its 30 days. `gone`: no longer at the provider; loam's copy is shown. */
  kept: boolean; gone: boolean;
};

/** A message's text as paragraphs: split at blank lines, each kept as it was written (its line breaks too). */
export function messagePara(body: string): string[] {
  return body.replace(/\r\n?/g, '\n').split(/\n(?:[ \t]*\n)+/).map((p) => p.replace(/^\n+|\n+$/g, '')).filter((p) => p.trim());
}
