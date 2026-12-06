import { describe, expect, it } from 'vitest';
import type { Message } from './chat';
import { briefLines, checkInLine, checkInNote, chosen, toggled, dateLong, dateShort, deskRoute, dropped, editionHref, gapAt, inOrder, kicker, movedLine, missingLine, namedIds, quietLine, readLine, sourceLine, storyHref, titled, under, when } from './desk';

describe('the Desk’s routes go by id', () => {
  it('#/desk is the first spark’s latest page; a spark; one page of it', () => {
    expect(deskRoute('#/desk')).toEqual({ view: 'page', spark: null, edition: null });
    expect(deskRoute('#/desk/')).toEqual({ view: 'page', spark: null, edition: null });
    expect(deskRoute('#/desk/3')).toEqual({ view: 'page', spark: 3, edition: null });
    expect(deskRoute('#/desk/3/17')).toEqual({ view: 'page', spark: 3, edition: 17 });
    expect(deskRoute(editionHref(3, 17))).toEqual({ view: 'page', spark: 3, edition: 17 });
  });

  it('anything else under #/desk is the first spark, and a code is no route', () => {
    expect(deskRoute('#/desk/BRD')).toEqual({ view: 'page', spark: null, edition: null });
    expect(deskRoute('#/desk/new')).toEqual({ view: 'new', spark: null, edition: null });
    expect(deskRoute('#/desk/draft/4')).toEqual({ view: 'draft', spark: null, edition: null, draft: 4 });
    expect(deskRoute('#/desk/3/talk')).toEqual({ view: 'talk', spark: 3, edition: null });
    expect(deskRoute('#/desk/3/brief')).toEqual({ view: 'brief', spark: 3, edition: null });
  });

  it('a document opens in the Reader, a note in Knowledge', () => {
    expect(storyHref({ document_id: '01kdesk000000000000000001', note: null })).toBe('#/reader/01kdesk000000000000000001');
    expect(storyHref({ document_id: null, note: { vault_id: 2, path: 'Garden/Birds.md' } })).toBe('#/knowledge/2/n/Garden%2FBirds.md');
  });
});

describe('what the page says', () => {
  it('dates in full and short, whatever the browser’s zone', () => {
    expect(dateLong('2026-11-12')).toBe('Thursday, 12 November 2026');
    expect(dateShort('2026-11-12', '2026-11-24')).toBe('Thu 12 Nov');
    expect(dateShort('2026-11-12', '2027-01-04')).toBe('12 Nov 2026');
  });

  it('a rail card’s kicker: its kind and where from, an archive’s date short', () => {
    expect(kicker({ kind: 'archive', where: '2026-10-27' }, '2026-11-24')).toBe('From the archive · Tue 27 Oct');
    expect(kicker({ kind: 'tangential', where: 'Allotments' })).toBe('Tangential · Allotments');
    expect(kicker({ kind: 'from-chat', where: null })).toBe('From your chat');
  });

  it('the source line, the read line and the quiet page', () => {
    expect(sourceLine({ source: 'Example Weekly', minutes: 4 })).toBe('Example Weekly · 4 min read');
    expect(sourceLine({ source: 'Example Weekly', minutes: null })).toBe('Example Weekly');
    expect(readLine({ agent: 'editor', stats: { read: 1, left_out: 0 } })).toBe('editor read 1 item for this page and left out 0.');
    expect(readLine({ agent: 'editor', stats: { read: 18, left_out: 3 } })).toBe('editor read 18 items for this page and left out 3.');
    expect(quietLine({ name: 'Garden birds' })).toBe('Nothing new worth your time on Garden birds today.');
  });
});

describe('Settings → Desk', () => {
  it('says what the editor lacks and what for', () => {
    expect(missingLine('editor', { scope: 'notes', why: 'it reads each spark’s note with get_note' }))
      .toBe('editor lacks a vault’s notes: it reads each spark’s note with get_note. Give it that on its page → Access.');
    expect(missingLine('editor', { scope: 'assigned', why: 'x' })).toBe('editor lacks Read its own goals: x. Give it that on its page → Access.');
    expect(missingLine('editor', { scope: 'websearch', why: 'x' })).toBe('editor lacks Web search: x. Give it that on its page → Access.');
  });
});

describe('the interview’s panel', () => {
  const draft = { where: 'Your Reader', at: '07:00', brief: {}, provenance: {} };

  it('only what’s said, and where it looks is your Reader: never a query, a feed or a sender', () => {
    expect(briefLines(draft)).toEqual([{ key: 'cadence', label: 'Where it looks · when', value: 'Your Reader · every morning at 07:00', from: null }]);
    const lines = briefLines({ ...draft, brief: { follows: 'Garden birds', starts_from: { vault_id: 1, path: 'Birds.md', title: 'Birds' },
      more_like: ['Field notes', 'Feeder tips'], leave_out: ['Adverts'], cadence: 'weekly' as const },
      provenance: { follows: 'said' as const, more_like: 'examples' as const, cadence: 'edited' as const } });
    expect(lines.map((l) => [l.label, l.value, l.from])).toEqual([
      ['Follows', 'Garden birds', 'From what you said'], ['Starts from', 'Birds', null], ['More like', 'Field notes; Feeder tips', 'From the examples'],
      ['Leave out', 'Adverts', null], ['Where it looks · when', 'Your Reader · weekly, on Mondays at 07:00', 'Your edit']]);
    const friday = briefLines({ ...draft, brief: { cadence: 'weekly' as const, weekday: 'fri' as const } });
    expect(friday.map((l) => l.value)).toEqual(['Your Reader · weekly, on Fridays at 07:00']);
  });

  it('when pages come, and the check-in', () => {
    expect(when('when-it-matters', '06:30')).toBe('only when something big happens, checked at 06:30');
    expect(when('daily', '06:30', 'fri')).toBe('every morning at 06:30'); // a day only means something weekly
    expect(when('weekly', '06:30')).toBe('weekly, on Mondays at 06:30'); // none: Monday, as before a day could be picked
    expect(when('weekly', '06:30', null)).toBe('weekly, on Mondays at 06:30');
    expect((['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const).map((d) => when('weekly', '07:00', d))).toEqual(
      ['Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays', 'Sundays'].map((d) => `weekly, on ${d} at 07:00`));
    expect(checkInLine({ check_in_at: '2026-11-26' }, '2026-11-24')).toBe('On Thu 26 Nov your chief of staff checks in for a minute: what was worth it, and what to drop.');
  });

  it('one choice per group of replies: the one your next message was', () => {
    expect(chosen(['Yes', 'Start fresh'], 'Start fresh')).toBe('Start fresh');
    expect(chosen(['Yes', 'Start fresh'], 'Something else')).toBeNull();
    expect(chosen(['Yes'], undefined)).toBeNull();
  });

  it('what loam shows goes under the message whose turn wrote it, once finished; else under the last finished reply', () => {
    const m = (id: string, author_id: number, state: Message['state']) => ({ id, author_id, state });
    const talk = [m('open', 1, 'done'), m('me1', 0, null), m('asked', 1, 'done'), m('me2', 0, null), m('later', 1, 'done')];
    expect(under('asked', talk)).toBe('asked'); // where it was set, not at the end
    expect(under(null, talk)).toBe('later'); // a draft from an earlier version
    expect(under('gone', talk)).toBe('later');
    expect(under('later', [...talk.slice(0, 4), m('later', 1, 'working')])).toBeNull(); // on its way: nowhere yet
    expect(under('later', [...talk.slice(0, 4), m('later', 1, 'failed')])).toBe('asked'); // failed: the last finished
    expect(under(null, [m('me1', 0, null)])).toBeNull();
  });
});

describe('the check-in', () => {
  it('before its date, a quiet note; tapping an item picks it and tapping again unpicks it', () => {
    expect(checkInNote('2026-11-26', '2026-11-24')).toMatch(/^Check-in on Thu 26 Nov\. Your chief of staff asks two questions about this spark/);
    expect(toggled([], 'a')).toEqual(['a']);
    expect(toggled(['a', 'b'], 'a')).toEqual(['b']);
  });
});

describe('a headline the editor wrote', () => {
  it('shows the source’s own title under it, and nothing when it is the title', () => {
    expect(titled({ headline: 'Wrens are nesting early', title: 'Wrens nest early' })).toBe('Titled: Wrens nest early');
    expect(titled({ headline: 'Wrens nest early', title: 'Wrens nest early' })).toBeNull();
  });
});

describe('the documents a message of yours names', () => {
  it('only in what loam wrote for you: a verdict, a check-in', () => {
    expect(namedIds('Yes, this: example 1 (01kdesk000000000000000001)')).toEqual(['01kdesk000000000000000001']);
    expect(namedIds('My check-in on this spark.\n\nWorth it: 01kdesk000000000000000001, 01kdesk000000000000000002.\n\nDrop: 01kdesk000000000000000001.'))
      .toEqual(['01kdesk000000000000000001', '01kdesk000000000000000002']);
    expect(namedIds('I liked 01kdesk000000000000000001')).toEqual([]);
  });
});

describe('the tabs’ order: drag a tab, or Alt+← / Alt+→ on it', () => {
  const tabs = ['A', 'B', 'C', 'D'];

  it('a pointer drops into the gap before the first tab whose middle is right of it', () => {
    const mids = [50, 150, 250, 350];
    expect([0, 49, 51, 150, 151, 349, 351, 999].map((x) => gapAt(x, mids))).toEqual([0, 0, 1, 1, 2, 3, 4, 4]);
  });

  it('a tab dropped into a gap: either side of itself changes nothing', () => {
    expect(dropped(tabs, 1, 0)).toEqual(['B', 'A', 'C', 'D']);
    expect(dropped(tabs, 1, 1)).toEqual(tabs);
    expect(dropped(tabs, 1, 2)).toEqual(tabs);
    expect(dropped(tabs, 1, 3)).toEqual(['A', 'C', 'B', 'D']);
    expect(dropped(tabs, 0, 4)).toEqual(['B', 'C', 'D', 'A']);
    expect(dropped(tabs, 3, 0)).toEqual(['D', 'A', 'B', 'C']);
    expect(tabs).toEqual(['A', 'B', 'C', 'D']); // a new list
  });

  it('Alt+← is the gap before its left neighbour, Alt+→ the one after its right neighbour', () => {
    expect(dropped(tabs, 2, 2 - 1)).toEqual(['A', 'C', 'B', 'D']);
    expect(dropped(tabs, 1, 1 + 2)).toEqual(['A', 'C', 'B', 'D']);
    expect(movedLine('Garden birds', 1, 4)).toBe('Moved Garden birds to position 2 of 4');
  });

  it('a load that was out across a move: its sparks in the order shown, when they are the same sparks', () => {
    const shown = [{ id: 3, name: 'Comets' }, { id: 1, name: 'Garden birds' }, { id: 2, name: 'Allotments' }];
    const loaded = [{ id: 1, name: 'Garden birds' }, { id: 2, name: 'Allotments and sheds' }, { id: 3, name: 'Comets' }];
    expect(inOrder(loaded, shown)).toEqual([{ id: 3, name: 'Comets' }, { id: 1, name: 'Garden birds' }, { id: 2, name: 'Allotments and sheds' }]);
    expect(inOrder(loaded.slice(1), shown)).toBeNull(); // one deleted elsewhere
    expect(inOrder([...loaded, { id: 4, name: 'Moths' }], shown)).toBeNull(); // one made elsewhere
    expect(inOrder([loaded[0], loaded[1], { id: 4, name: 'Moths' }], shown)).toBeNull(); // as many, not the same
    expect(inOrder(loaded, null)).toBeNull();
  });
});
