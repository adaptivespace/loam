import { describe, expect, it } from 'vitest';
import { FIRST, GROUPS, settingsHref, settingsRedirect, settingsRoute } from './settings';
import { pageSettingsOf } from './pagesettings';

describe('Settings routes', () => {
  it('its groups, and every section at its address', () => {
    expect(GROUPS.map((g) => [g.label, g.items.map((i) => `${i.id} ${i.label}`)])).toEqual([
      ['loam', ['version About', 'appearance Appearance', 'backups Backups', 'setup Setup']],
      ['You', ['addresses Addresses', 'tags Tags', 'password Password', 'sessions Sign-in and devices']],
      ['Connections', ['sources Sources', 'links Shared links', 'shared Shared calendars']],
      ['Agents', ['providers Providers', 'agents Agents', 'channels Channels', 'skills Skills', 'memory User & Memory']],
      ['Safety', ['levels Who can see what', 'approvals Approval rules', 'secrets Secrets']],
    ]);
    expect(FIRST).toBe('version'); // a desktop's #/settings opens on About
    for (const id of GROUPS.flatMap((g) => g.items.map((i) => i.id))) {
      expect(settingsRoute(`#/settings/${id}`), id).toEqual({ section: id, id: null, tab: null });
      expect(settingsRedirect(`#/settings/${id}`), id).toBeNull(); // current: no redirect
    }
  });
  it('reads a section, a detail page and an agent’s tab', () => {
    expect(settingsRoute('#/settings')).toEqual({ section: null, id: null, tab: null });
    expect(settingsRoute('#/settings/')).toEqual({ section: null, id: null, tab: null });
    expect(settingsRoute('#/settings/tags')).toEqual({ section: 'tags', id: null, tab: null });
    expect(settingsRoute('#/settings/levels')).toEqual({ section: 'levels', id: null, tab: null });
    expect(settingsRoute('#/settings/addresses')).toEqual({ section: 'addresses', id: null, tab: null });
    expect(settingsRoute('#/settings/memory')).toEqual({ section: 'memory', id: null, tab: null });
    expect(settingsRoute('#/settings/memory?agent=7')).toEqual({ section: 'memory', id: null, tab: null, agent: 7 }); // its memories, filtered
    expect(settingsRoute('#/settings/memory?agent=0')).toEqual({ section: 'memory', id: null, tab: null, agent: 0 }); // from your words
    expect(settingsRoute('#/settings/sources/12')).toEqual({ section: 'sources', id: 12, tab: null });
    expect(settingsRoute('#/settings/channels/new')).toEqual({ section: 'channels', id: 'new', tab: null });
    expect(settingsRoute('#/settings/shared/3')).toEqual({ section: 'shared', id: 3, tab: null });
    expect(settingsRoute('#/settings/skills/5')).toEqual({ section: 'skills', id: 5, tab: null });
    expect(settingsRoute('#/settings/agents/7')).toEqual({ section: 'agents', id: 7, tab: 'rights' }); // What it can do
    expect(settingsRoute('#/settings/agents/7/access')).toEqual({ section: 'agents', id: 7, tab: 'access' });
    expect(settingsRoute('#/settings/agents/new/access')).toEqual({ section: 'agents', id: 'new', tab: 'access' });
    expect(settingsRoute('#/settings/channels/4/91')).toEqual({ section: 'channels', id: 4, tab: null, message: 91 }); // a search hit
  });
  it('an agent’s run log is its Runs tab, at the hash it always had', () => {
    expect(settingsRedirect('#/settings/agents/7/runs')).toBeNull();
    expect(settingsRoute('#/settings/agents/7/runs')).toEqual({ section: 'agents', id: 7, tab: 'runs' });
  });
  it('an unknown tab is the first; anything else unknown is bare Settings', () => {
    expect(settingsRoute('#/settings/agents/7/nope').tab).toBe('rights');
    expect(settingsRoute('#/settings/agents/7/schedule').tab).toBe('rights'); // the Schedule tab went
    for (const h of ['#/settings/nope', '#/settings/appearance/3', '#/settings/sources/0', '#/settings/sources/x', '#/settings/sources/3/log',
      '#/settings/agents/7/runs/2', '#/settings/integrations/3', '#/settings/levels/3', '#/settings/links/3', '#/settings/addresses/3',
      '#/settings/channels/new/3', '#/settings/skills/new', '#/settings/memory/3', '#/settings/memory?agent=07', '#/settings/memory?agent=x',
      '#/settings/agents?agent=3', '#/settings/skills/5/files', '#/settings/channels/4/x', '#/settings/channels/4/0', '#/settings/channels/4/9/1', '#/settings/sources/3/9',
      // gone from Settings: only ever redirected, never shown
      '#/settings/about', '#/settings/access', '#/settings/timezone', '#/settings/briefing', '#/settings/reader', '#/settings/desk']) {
      expect(settingsRoute(h), h).toEqual({ section: null, id: null, tab: null });
    }
  });
  it('sends old links to where they live now', () => {
    expect(settingsRedirect('#/settings/integrations')).toBe('#/settings/sources');
    expect(settingsRedirect('#/settings/integrations/4')).toBe('#/settings/sources/4');
    expect(settingsRedirect('#/settings/integrations/new')).toBe('#/settings/sources/new');
    expect(settingsRedirect('#/settings/accounts/2')).toBe('#/settings/channels/2');
    expect(settingsRedirect('#/settings/accounts')).toBe('#/settings/channels');
    expect(settingsRedirect('#/daily/configure')).toBe('#/daily/settings'); // the Daily page's Configure tab, before
    expect(settingsRedirect('#/settings/agents/7/memory')).toBe('#/settings/memory?agent=7'); // an agent's Memory tab, before an earlier change
    expect(settingsRedirect('#/settings/agents/new/memory')).toBeNull();
    expect(settingsRoute('#/settings/agents/7/memory').tab).toBe('rights'); // were it reached: no such tab
    expect(settingsRedirect('#/settings/sources/4')).toBeNull();
    expect(settingsRedirect('#/settings')).toBeNull();
    expect(settingsRedirect('#/settings/integrationsx')).toBeNull();
    expect(settingsRedirect('#/daily')).toBeNull();
    expect(settingsRedirect('#/daily/3')).toBeNull();
  });
  it('sends the sections an earlier change moved or renamed to their new place', () => {
    expect(settingsRedirect('#/settings/about')).toBe('#/settings/memory'); // User & Memory
    expect(settingsRedirect('#/settings/about?agent=7')).toBe('#/settings/memory?agent=7');
    expect(settingsRedirect('#/settings/about?agent=0')).toBe('#/settings/memory?agent=0');
    expect(settingsRedirect('#/settings/access')).toBe('#/settings/levels'); // Who can see what
    expect(settingsRedirect('#/settings/timezone')).toBe('#/settings/appearance'); // a part of Appearance
    expect(settingsRedirect('#/settings/briefing')).toBe('#/daily/settings'); // on their pages
    expect(settingsRedirect('#/settings/reader')).toBe('#/reader/settings');
    expect(settingsRedirect('#/settings/desk')).toBe('#/desk/settings');
    for (const h of ['#/settings/about/3', '#/settings/about?agent=x', '#/settings/access/3', '#/settings/constructor', '#/settings/toString']) {
      expect(settingsRedirect(h), h).toBeNull();
    }
    // Each lands somewhere real: a section, or a page's own settings.
    for (const old of ['about', 'access', 'timezone', 'briefing', 'reader', 'desk']) {
      const to = settingsRedirect(`#/settings/${old}`)!;
      expect(settingsRoute(to).section !== null || pageSettingsOf(to) !== null, old).toBe(true);
    }
  });
  it('the sidebar link opens the stop while it is on, else Settings', () => {
    expect(settingsHref(false)).toBe('#/settings');
    expect(settingsHref(true)).toBe('#/settings/approvals');
  });
});

describe('a page’s own settings', () => {
  it('the Daily briefing’s, the Reader’s and the Desk’s, at #/<page>/settings', () => {
    expect(['#/daily/settings', '#/reader/settings', '#/desk/settings'].map(pageSettingsOf)).toEqual(['daily', 'reader', 'desk']);
    for (const h of ['#/daily', '#/daily/settings/1', '#/reader/sources', '#/desk/3', '#/chat/settings', '#/settings', '#/settings/reader']) {
      expect(pageSettingsOf(h), h).toBeNull();
    }
  });
});
