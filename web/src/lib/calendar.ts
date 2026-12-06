// Settings → Setup's "Your calendar" (ADR 0062): what CalendarStep.svelte sends to connect one. A link to
// your calendar is the ics kind, read only, the link itself the secret; a calendar account is the caldav kind, its
// server and username its settings (a username isn't a secret: the owner, 2026-11-27) and its password the secret, read
// only unless "Let loam add events too" is ticked. Secrets go in `values`, which loam saves in its own store under names
// it picks, never in `config`, which Settings → Sources shows.

export type How = 'link' | 'account';
export type CalendarFields = { link: string; server: string; username: string; password: string; write: boolean };

export type Connect = {
  kind: 'ics' | 'caldav'; config: Record<string, string>; values: Record<string, string>; permission: 'read' | 'read_write'; code: string;
};

/** The body of POST /integrations/connect for what the owner chose and typed: only that way's fields. */
export function connectBody(how: How, f: CalendarFields, code: string): Connect {
  return how === 'link'
    ? { kind: 'ics', config: {}, values: { url: f.link }, permission: 'read', code }
    : { kind: 'caldav', config: { url: f.server.trim(), username: f.username.trim() }, values: { password: f.password },
        permission: f.write ? 'read_write' : 'read', code };
}
