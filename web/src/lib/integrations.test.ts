import { describe, expect, it } from 'vitest';
import { dreamSaid, dreamsSaid, entryFrom, hooked, hookReach, hookUrl, nextDreamSaid, pulled, type Dream, type Dreams } from './integrations.svelte';

describe('A declared kind', () => {
  it('is pulled unless it says otherwise', () => {
    expect(pulled({ ways_in: ['pull'] })).toBe(true);
    expect(pulled({ ways_in: ['push'] })).toBe(false); // Kindle's: pushed, so no interval, Test, sources or Sync now
    expect(pulled({ ways_in: ['import', 'pull'] })).toBe(true);
    expect(pulled({})).toBe(true); // an answer from before the declaration
    expect(pulled(null)).toBe(true);
  });
});

describe('The nightly dream’s last outcomes', () => {
  const night = (outcome: Dream['outcome'], more: Partial<Dream> = {}): Dream => ({ id: 1, at: '2026-11-16T02:00:00.000Z', outcome, conclusions: null, reason: null, ...more });

  it('says each outcome in plain words, a refusal with its reason', () => {
    expect(dreamSaid(night('scheduled', { conclusions: 3 }))).toBe('asked Honcho to dream: 3 new conclusions');
    expect(dreamSaid(night('scheduled', { conclusions: 1 }))).toBe('asked Honcho to dream: 1 new conclusion');
    expect(dreamSaid(night('scheduled'))).toBe('asked Honcho to dream'); // kept earlier: no count
    expect(dreamSaid(night('nothing_new'))).toBe('nothing new to dream about');
    expect(dreamSaid(night('refused', { reason: 'dreams are off in Honcho (DREAM_ENABLED)' }))).toBe('refused: dreams are off in Honcho (DREAM_ENABLED)');
    expect(dreamSaid(night('refused'))).toBe('refused by Honcho');
  });

  it('counts them, leaving out an outcome none had', () => {
    expect(dreamsSaid([])).toBe('None yet.');
    expect(dreamsSaid([night('nothing_new')])).toBe('The first: nothing new to dream about.');
    const mixed = [night('refused'), ...Array<Dream>(11).fill(night('nothing_new')), night('scheduled'), night('scheduled')];
    expect(dreamsSaid(mixed)).toBe('Of the last 14 nights: a dream asked for on 2, nothing new on 11, refused on 1.');
    expect(dreamsSaid([night('scheduled'), night('nothing_new')])).toBe('Of the last 2 nights: a dream asked for on 1, nothing new on 1.');
  });

  it('says when the next is, and each one’s time in loam’s timezone', () => {
    const next = (day: 'now' | 'tonight' | 'today' | 'tomorrow'): Dreams => ({ dream_at: '03:00', timezone: 'Europe/Berlin', ran: day !== 'now', next: { at: '', day }, dreams: [] });
    expect(nextDreamSaid(next('tonight'))).toBe('tonight at 03:00');
    expect(nextDreamSaid(next('tomorrow'))).toBe('tomorrow at 03:00');
    expect(nextDreamSaid(next('now'))).toBe('now (the one at 03:00 hasn’t run yet)');
    expect(nextDreamSaid({ ...next('tonight'), next: { at: null, day: 'waiting' } })).toBe('once Memory works again'); // failing, or needing you
  });

});

describe('A hook', () => {
  it('is a kind whose shape is an Inbox entry', () => {
    expect(hooked({ shapes: ['inbox_entry'] })).toBe(true);
    expect(hooked({ shapes: ['document_with_highlights'] })).toBe(false); // Kindle's
    expect(hooked(null)).toBe(false);
  });

  it('is called at loam’s public address when it has one, else where the page is', () => {
    expect(hookUrl(12, { public_url: 'https://loam.example.org/', https: 'auto' }, 'http://192.168.1.5:8484')).toBe('https://loam.example.org/api/v1/integrations/12/push');
    expect(hookUrl(12, { public_url: null, https: 'off' }, 'http://192.168.1.5:8484')).toBe('http://192.168.1.5:8484/api/v1/integrations/12/push');
    expect(hookUrl(12, null, 'https://loam.local')).toBe('https://loam.local/api/v1/integrations/12/push');
  });

  it('says who can reach it, for each way loam serves https', () => {
    expect(hookReach({ https: 'auto', public_url: 'https://loam.example.org' }, 'https:')).toMatch(/any app that has a token can call this hook.*Zapier/);
    expect(hookReach({ https: 'internal', public_url: 'https://loam.local' }, 'https:')).toMatch(/your own network.*Home Assistant.*can’t reach it/);
    expect(hookReach({ https: 'off', public_url: 'https://loam.tail1234.ts.net' }, 'http:')).toMatch(/something in front of it.*only if that address is public/);
    expect(hookReach({ https: 'off', public_url: 'http://loam.local:8484' }, 'https:')).toMatch(/plain http.*only from your own network/); // what loam was told wins
    expect(hookReach({ https: 'off', public_url: null }, 'http:')).toMatch(/plain http/);
    expect(hookReach({ https: 'off', public_url: null }, 'https:')).toMatch(/something in front of it/); // your own proxy, unnamed
  });

  it('names a hook’s entries in your Inbox by the hook', () => {
    const list = [{ id: 7, name: 'Home Assistant' }, { id: 12, name: 'Shortcuts' }];
    expect(entryFrom({ source: 'webhook', key: '12:plumber' }, list)).toBe('Shortcuts');
    expect(entryFrom({ source: 'webhook', key: '9:x' }, list)).toBe('A hook'); // deleted, or not loaded yet
    expect(entryFrom({ source: 'notes', key: '7:x' }, list)).toBe('notes');
  });
});
