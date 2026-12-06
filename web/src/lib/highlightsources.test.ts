import { describe, expect, it } from 'vitest';
import { tabOf } from './highlights';
import { connectHref, countsSaid, isHighlightKind, pulls, SOURCE_NAMES, sourceHref, sourceOf, SOURCES_TAB, syncSaid } from './highlightsources';
import { settingsRoute } from './settings';

describe('Highlights’ Sources', () => {
  it('is a tab of its own, in its address, with a source in the pane', () => {
    expect(tabOf(SOURCES_TAB)).toBe('sources');
    expect(tabOf(sourceHref('reader'))).toBe('sources');
    expect(tabOf(sourceHref(7))).toBe('sources');
    expect(tabOf('#/highlights')).toBe('document');
    expect(sourceOf(SOURCES_TAB)).toBeNull();
    expect(sourceOf(sourceHref('reader'))).toBe('reader');
    expect(sourceOf(sourceHref(7))).toBe(7);
    expect(sourceOf(sourceHref('kindle'))).toBe('kindle'); // a kind whose integration is gone, its books still here
    expect(sourceOf('#/highlights/sources/ics')).toBeNull();
    for (const h of ['#/highlights/sources/0', '#/highlights/sources/x', '#/highlights/sources/7/more', '#/highlights/favorites']) expect(sourceOf(h)).toBeNull();
  });

  it('names each source that isn’t an integration', () => {
    expect(SOURCE_NAMES).toEqual({ reader: 'The Reader', kindle: 'Kindle', snipd: 'Snipd' });
  });

  it('says what a source holds, in its own words', () => {
    expect(countsSaid({ documents: 3, highlights: 12, newest_at: null }, 'kindle')).toBe('3 books · 12 highlights');
    expect(countsSaid({ documents: 1, highlights: 1, newest_at: null }, 'snipd')).toBe('1 episode · 1 highlight');
    expect(countsSaid({ documents: 2, highlights: 5, newest_at: null }, 'reader')).toBe('2 articles · 5 highlights');
    expect(countsSaid(undefined, 'kindle')).toBe('No highlights yet');
  });

  it('says its sync as Settings → Sources does', () => {
    expect(syncSaid({ enabled: false, syncing: false, last_success_at: null })).toBe('Disabled');
    expect(syncSaid({ enabled: true, syncing: true, last_success_at: null })).toBe('Syncing…');
    expect(syncSaid({ enabled: true, syncing: false, last_success_at: null })).toBe('Not synced yet');
    expect(syncSaid({ enabled: true, syncing: false, last_success_at: new Date(Date.now() - 3 * 60_000).toISOString() })).toMatch(/^Synced 3m ago$/);
  });

  it('syncs only what loam pulls, and connects a kind in Settings with that kind picked', () => {
    expect(pulls({ ways_in: ['pull'] })).toBe(true);
    expect(pulls({ ways_in: ['push'] })).toBe(false);
    expect(isHighlightKind('kindle') && isHighlightKind('snipd') && !isHighlightKind('ics')).toBe(true);
    expect(settingsRoute(connectHref('snipd'))).toEqual({ section: 'sources', id: 'new', tab: null, kind: 'snipd' });
    expect(settingsRoute('#/settings/sources/new?kind=Bad!')).toEqual({ section: null, id: null, tab: null });
  });
});
