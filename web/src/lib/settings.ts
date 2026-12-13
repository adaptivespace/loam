// Settings' map: its sections in their groups (loam, You, Connections, Agents, Safety), and where a #/settings hash
// leads. A section is #/settings/<section>; a detail page is #/settings/<section>/<id|new>, an agent's with a tab after
// it, a channel's with a message's id after it (a search hit). User & Memory takes an agent to filter its memories
// by: #/settings/memory?agent=<id>. About, loam's version and source, is #/settings/version. Setup, what's left of
// setting loam up and where it's reached, is #/settings/setup. Secrets, loam's own secret store, is
// #/settings/secrets (ADR 0061). Backups, loam's own nightly ones, are #/settings/backups. Password,
// changing yours with your current one and a fresh code, is #/settings/password. Addresses, you on each channel,
// is #/settings/addresses, and Who can see what, the levels of loam's own data and the #private rules, is
// #/settings/levels. Providers, what agents run on (ADR 0071), is #/settings/providers: one page, a card each, its flows in
// dialogs, so no detail page. Timezone is a part of Appearance; the Daily briefing's, the Reader's and the Desk's settings
// are on those pages (lib/pagesettings).

export type Section = 'version' | 'appearance' | 'backups' | 'setup' | 'addresses' | 'tags' | 'password' | 'sessions' | 'sources' | 'links' | 'shared' | 'providers' | 'agents' | 'channels' | 'skills' | 'memory' | 'levels' | 'approvals' | 'secrets';
export type AgentTab = 'rights' | 'profile' | 'access' | 'tokens' | 'runs' | 'versions';
export type SettingsRoute = { section: Section | null; id: number | 'new' | null; tab: AgentTab | null; message?: number; agent?: number; kind?: string };

export const GROUPS: { label: string; items: { id: Section; label: string }[] }[] = [
  { label: 'loam', items: [{ id: 'version', label: 'About' }, { id: 'appearance', label: 'Appearance' }, { id: 'backups', label: 'Backups' }, { id: 'setup', label: 'Setup' }] },
  { label: 'You', items: [{ id: 'addresses', label: 'Addresses' }, { id: 'tags', label: 'Tags' }, { id: 'password', label: 'Password' }, { id: 'sessions', label: 'Sign-in and devices' }] },
  { label: 'Connections', items: [{ id: 'sources', label: 'Sources' }, { id: 'links', label: 'Shared links' }, { id: 'shared', label: 'Shared calendars' }] },
  { label: 'Agents', items: [{ id: 'providers', label: 'Providers' }, { id: 'agents', label: 'Agents' }, { id: 'channels', label: 'Channels' }, { id: 'skills', label: 'Skills' }, { id: 'memory', label: 'User & Memory' }] },
  { label: 'Safety', items: [{ id: 'levels', label: 'Who can see what' }, { id: 'approvals', label: 'Approval rules' }, { id: 'secrets', label: 'Secrets' }] },
];
/** The section a desktop's bare #/settings opens on: the first. */
export const FIRST: Section = GROUPS[0].items[0].id;
const SECTIONS = new Set<string>(GROUPS.flatMap((g) => g.items.map((i) => i.id)));
const WITH_DETAIL = new Set<string>(['sources', 'shared', 'agents', 'skills', 'channels']);
/** An agent's tabs; a new agent has only the first three, the ones its draft is made of. The first, What it can do,
 *  is its rights at a glance and the guided flow that changes them. Its memories are on User & Memory. */
export const AGENT_TABS: AgentTab[] = ['rights', 'profile', 'access', 'tokens', 'runs', 'versions'];
export const DRAFT_TABS: AgentTab[] = ['rights', 'profile', 'access'];

/** Where a hash under #/settings leads. Anything it doesn't know is the bare #/settings: the first section on a
 *  desktop, the index on a phone. An agent's unknown tab is its first. */
export function settingsRoute(hash: string): SettingsRoute {
  const none: SettingsRoute = { section: null, id: null, tab: null };
  const memory = hash.match(/^#\/settings\/memory\?agent=(0|[1-9]\d*)$/); // 0: what Honcho concludes from your words
  if (memory) return { section: 'memory', id: null, tab: null, agent: Number(memory[1]) };
  // A new source of one kind (Highlights' Connect Kindle, Connect Snipd): the form with that kind picked.
  const preset = hash.match(/^#\/settings\/sources\/new\?kind=([a-z][a-z0-9-]{0,39})$/);
  if (preset) return { section: 'sources', id: 'new', tab: null, kind: preset[1] };
  const [section, id, tab, ...rest] = hash.replace(/^#\/settings\/?/, '').split('/');
  if (!SECTIONS.has(section) || rest.length) return none;
  if (id === undefined || id === '') return { section: section as Section, id: null, tab: null };
  if (!WITH_DETAIL.has(section) || !/^(new|[1-9]\d*)$/.test(id) || (section === 'skills' && id === 'new')) return none; // a skill is imported on the list
  if (section === 'channels' && tab !== undefined && id !== 'new' && /^[1-9]\d*$/.test(tab)) {
    return { section: 'channels', id: Number(id), tab: null, message: Number(tab) };
  }
  if (tab !== undefined && section !== 'agents') return none;
  return {
    section: section as Section, id: id === 'new' ? 'new' : Number(id),
    tab: section === 'agents' ? (AGENT_TABS.find((t) => t === tab) ?? 'rights') : null,
  };
}

/** Sections an earlier change moved or renamed, at their new address: User & Memory was `about`, Who can see what was Access,
 *  Timezone is a part of Appearance, and the Daily briefing's, the Reader's and the Desk's settings are on those pages.
 *  An old id is never used again for another section. */
const MOVED: Record<string, string> = {
  about: '#/settings/memory', access: '#/settings/levels', timezone: '#/settings/appearance',
  briefing: '#/daily/settings', reader: '#/reader/settings', desk: '#/desk/settings',
};

/** The hash an old Settings link now lives at, or null when it's current: Integrations became Sources, Accounts
 *  became Channels, the Daily page's Configure tab (#/daily/configure) became its settings, an agent's Memory tab is
 *  User & Memory filtered to it, and the sections in MOVED. (An agent's run log, #/settings/agents/<id>/runs, is
 *  its Runs tab at the same hash.) */
export function settingsRedirect(hash: string): string | null {
  if (hash === '#/daily/configure') return '#/daily/settings';
  const memory = hash.match(/^#\/settings\/(?:agents\/([1-9]\d*)\/memory|about\?agent=(0|[1-9]\d*))$/);
  if (memory) return `#/settings/memory?agent=${memory[1] ?? memory[2]}`;
  const moved = hash.match(/^#\/settings\/([a-z]+)$/);
  if (moved && Object.hasOwn(MOVED, moved[1])) return MOVED[moved[1]];
  const m = hash.match(/^#\/settings\/(integrations|accounts)(\/.*)?$/);
  return m ? `#/settings/${m[1] === 'integrations' ? 'sources' : 'channels'}${m[2] ?? ''}` : null;
}

/** Where the Settings link goes: to the stop while it's on, which its one badge says (what waits for you is the Inbox's). */
export const settingsHref = (stopped: boolean) => (stopped ? '#/settings/approvals' : '#/settings');
