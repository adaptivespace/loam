import { describe, expect, it } from 'vitest';
import { PAGES, pageOf, pagesOf, SECTIONS, sectionOf, themeOf, THEMES } from './pages';

const labels = (s: { label: string }[]) => s.map((x) => x.label);

describe('the sections in their themes', () => {
  it('the Inbox alone, then Plan, Read, Explore and Do, each its pages as tabs', () => {
    expect(labels(THEMES)).toEqual(['Plan', 'Read', 'Explore', 'Do']);
    expect(THEMES.map((t) => [t.label, labels(pagesOf(t.id))])).toEqual([
      ['Plan', ['Horizons', 'Calendar']],
      ['Read', ['Daily briefing', 'Reader', 'Highlights']],
      ['Explore', ['Desk', 'Notes']],
      ['Do', ['Chat', 'Contacts']],
    ]);
    expect(labels(SECTIONS)).toEqual(['Inbox', 'Horizons', 'Calendar', 'Daily briefing', 'Reader', 'Highlights', 'Desk', 'Notes', 'Chat', 'Contacts']);
  });

  it('a section’s theme: none for the Inbox, Settings or a hidden page', () => {
    expect(themeOf('')?.id).toBe('plan');
    expect(themeOf('calendar')?.id).toBe('plan');
    expect(themeOf('desk')?.id).toBe('explore');
    expect(themeOf('contacts')?.id).toBe('do');
    for (const id of ['inbox', 'messages', 'gone', undefined]) expect(themeOf(id)).toBeUndefined();
  });

  it('every page is routed, the hidden one too, and only the visible ones are sections', () => {
    expect(pageOf('#/daily')?.label).toBe('Daily briefing');
    expect(pageOf('#/daily/12')?.id).toBe('daily'); // its address stays
    expect(pageOf('#/messages/4')?.id).toBe('messages');
    expect(pageOf('#/settings')).toBeUndefined();
    expect(SECTIONS.some((s) => s.id === 'messages')).toBe(false);
    expect(PAGES.filter((p) => !p.hidden && p.id !== 'inbox').every((p) => THEMES.some((t) => t.id === p.theme))).toBe(true);
  });

  it('the planner’s views are sections too: Calendar in focus mode, else Horizons; Settings and a hidden page none', () => {
    for (const hash of ['', '#', '#/', '#/elsewhere']) expect(sectionOf(hash)).toBe('');
    for (const hash of ['#/calendar', '#/calendar/week']) expect(sectionOf(hash)).toBe('calendar');
    for (const hash of ['#/settings', '#/settings/appearance', '#/messages/4']) expect(sectionOf(hash)).toBeUndefined();
    expect(sectionOf('#/inbox')).toBe('inbox');
  });

  it('a document opened from Highlights is in Highlights, though the Reader shows it', () => {
    const doc = '#/reader/01kslow000000000000000001';
    expect(pageOf(`${doc}/highlights?from=highlights`)?.id).toBe('reader');
    expect(sectionOf(`${doc}/highlights?from=highlights`)).toBe('highlights');
    expect(sectionOf(`${doc}?from=highlights`)).toBe('highlights');
    expect(sectionOf(`${doc}/highlights`)).toBe('reader');
    expect(sectionOf('#/highlights/review')).toBe('highlights');
    expect(sectionOf('#/highlights/favorites')).toBe('highlights');
    expect(sectionOf('#/highlights/favorites/01khigh000000000000000006')).toBe('highlights'); // one shown
    expect(sectionOf(`${doc}?h=01khigh000000000000000006&from=highlights`)).toBe('highlights');
    expect(sectionOf(`${doc}?h=01khigh000000000000000006&from=favorites/01khigh000000000000000006`)).toBe('highlights'); // a favorite's passage
    expect(sectionOf(`${doc}?from=favorites`)).toBe('reader'); // no favorite named
    expect(sectionOf(`${doc}/highlights?from=sources/12`)).toBe('highlights'); // from Highlights' Sources
    expect(sectionOf(`${doc}?from=sources/feed/3`)).toBe('reader'); // from the Reader's
    expect(sectionOf('#/settings')).toBeUndefined();
  });
});
