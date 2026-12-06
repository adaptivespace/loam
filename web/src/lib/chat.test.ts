import { describe, expect, it } from 'vitest';
import type { Agent } from './agents';
import { addFiles, archiveSaid, changeLabel, deleteAsked, groupDeleteAsked, moveSaid, pick, prune, range, readSections, replyDetails, addressee,
  chatRoute, FILE_MAX, FILES_MAX, handsOff, messageBody, needsPoll, onItsWay, open, retryable, SECTION_SHOWS, SECTIONS_KEY, sections, STALE_MS,
  suggestions, turnLabel, answering, levelWords, type Conversation, type Group, type Message, type Remembered } from './chat';

const agent = (id: number, name: string, state: Agent['state'] = 'enabled') => ({ id, name, state, description: '' }) as Agent;
const AGENTS = [agent(1, 'assistant'), agent(2, 'Ben'), agent(3, 'asa', 'paused'), agent(4, 'quasar'), agent(5, 'assistant bot')];
const msg = (state: Message['state'], more: Partial<Message> = {}): Message =>
  ({ id: String(Math.random()), author_id: 1, author: 'assistant', text: '', state, error: null, waiting: null, run_id: null, cost_usd: null, created_at: '', ...more });

describe('chat', () => {
  it('reads the route', () => {
    expect(chatRoute('#/chat')).toEqual({ view: 'list' });
    expect(chatRoute('#/chat/new')).toEqual({ view: 'new' });
    expect(chatRoute('#/chat/01JD5Z8Q7W3V2X1Y0Z9A8B7C6D')).toEqual({ view: 'open', id: '01JD5Z8Q7W3V2X1Y0Z9A8B7C6D' });
    expect(chatRoute('#/chat/nope')).toEqual({ view: 'list' });
    expect(chatRoute('#/chat/01JD5Z8Q7W3V2X1Y0Z9A8B7C6D?m=01JD5Z8Q7W3V2X1Y0Z9A8B7C6E')) // a search hit's message
      .toEqual({ view: 'open', id: '01JD5Z8Q7W3V2X1Y0Z9A8B7C6D', at: '01JD5Z8Q7W3V2X1Y0Z9A8B7C6E' });
    expect(chatRoute('#/chat/new?m=01JD5Z8Q7W3V2X1Y0Z9A8B7C6E')).toEqual({ view: 'list' });
    expect(chatRoute('#/chat/new?group=12')).toEqual({ view: 'new', group: 12 }); // a group's New chat in this group
    expect(chatRoute('#/chat/new?group=0')).toEqual({ view: 'list' });
    expect(chatRoute('#/chat/new?group=work')).toEqual({ view: 'list' });
    expect(chatRoute('#/chat/01JD5Z8Q7W3V2X1Y0Z9A8B7C6D?m=nope')).toEqual({ view: 'list' });
  });

  it('hands a turn off only when the message starts with @', () => {
    expect(handsOff('@ben what do you think?')).toBe(true);
    expect(handsOff('  @ben what do you think?')).toBe(true);
    expect(handsOff('Ask @ben about it')).toBe(false);
    expect(handsOff('What’s on?')).toBe(false);
  });

  it('starts a new chat with @name, any case, an enabled agent and something to say', () => {
    expect(addressee('  @Assistant  What’s on\nthis week? ', AGENTS)).toEqual({ agent: AGENTS[0], text: 'What’s on\nthis week?' });
    expect(addressee('What’s on?', AGENTS)).toEqual({ error: 'Start with @ and the agent’s name, e.g. @assistant' });
    expect(addressee('@asa hi', AGENTS)).toEqual({ error: 'No enabled agent is called @asa' });
    expect(addressee('@nobody hi', AGENTS)).toEqual({ error: 'No enabled agent is called @nobody' });
    expect(addressee('@ben', AGENTS)).toEqual({ error: 'What do you want to ask @Ben?' });
    expect(addressee('@assistant, are you there?', AGENTS)).toEqual({ agent: AGENTS[0], text: 'are you there?' });
    expect(addressee('@assistant? hi', AGENTS)).toEqual({ agent: AGENTS[0], text: 'hi' });
    expect(addressee('@Assistant Bot status?', AGENTS)).toEqual({ agent: AGENTS[4], text: 'status?' });
    expect(addressee('@assistantb hi', AGENTS)).toEqual({ error: 'No enabled agent is called @assistantb' });
  });

  it('completes an @name, enabled agents only, prefix matches first', () => {
    expect(suggestions('as', AGENTS).map((a) => a.name)).toEqual(['assistant', 'assistant bot', 'quasar']);
    expect(suggestions('', AGENTS).map((a) => a.name)).toEqual(['assistant', 'assistant bot', 'Ben', 'quasar']);
  });

  it('says what a turn on its way is doing, and asks again while one is', () => {
    expect(turnLabel(msg('waiting', { waiting: 'queued' }))).toBe('Waiting to start…');
    expect(turnLabel(msg('waiting', { waiting: 'busy' }))).toBe('Waiting: assistant is busy with another run');
    expect(turnLabel(msg('waiting', { waiting: 'capped' }))).toBe('Waiting: assistant has answered all its chat turns for today');
    expect(turnLabel(msg('waiting', { waiting: 'not_built' }))).toBe("Waiting: loam's agent runner doesn't have assistant's runtime (Settings → Agents says how to add it)");
    expect(turnLabel(msg('working'))).toBe('Working…');
    expect(turnLabel(msg('waiting', { waiting: 'deleted', author: 'assistant (deleted)' }))).toBe('Its agent was deleted');
    expect(open([msg(null), msg('done')])).toBe(false);
    expect(open([msg(null), msg('starting')])).toBe(true);
  });

  it('offers Stop on a turn on its way', () => {
    expect(['waiting', 'starting', 'working'].map((s) => onItsWay(msg(s as Message['state'])))).toEqual([true, true, true]);
    expect([null, 'done', 'failed'].map((s) => onItsWay(msg(s as Message['state'])))).toEqual([false, false, false]);
  });

  it('follows the events stream while it talks, and asks itself when there is none or it fell silent', () => {
    const now = 100_000;
    expect(needsPoll(1, now - 1000, now)).toBe(false); // open, heard a second ago
    expect(needsPoll(0, now - 1000, now)).toBe(false); // connecting again
    expect(needsPoll(1, now - STALE_MS, now)).toBe(true); // silent too long
    expect(needsPoll(2, now, now)).toBe(true); // closed for good
    expect(needsPoll(null, now, now)).toBe(true); // no EventSource
  });

  it('offers Retry only on the newest message, once it failed', () => {
    const failed = msg('failed', { error: 'API Error: 401' });
    expect(retryable([msg(null), failed])).toBe(failed);
    expect(retryable([failed, msg(null)])).toBeNull();
    expect(retryable([])).toBeNull();
  });
});

describe('what a reply did', () => {
  it('says what was done to what', () => {
    expect(changeLabel({ kind: 'goal', action: 'created' })).toBe('Created goal');
    expect(changeLabel({ kind: 'comment', action: 'changed' })).toBe('Edited a comment on');
    expect(changeLabel({ kind: 'contact', action: 'changed' })).toBe('Updated contact');
  });
  it('gives the model and the cost when they are known', () => {
    expect(replyDetails({ model: 'claude-sonnet-5-5', cost_usd: 0.123 })).toEqual(['claude-sonnet-5-5', '$0.12']);
    expect(replyDetails({ model: '', cost_usd: null })).toEqual(['default model']);
    expect(replyDetails({ model: null, cost_usd: 0.5 })).toEqual(['$0.50']); // its agent is deleted, and its versions with it
    expect(replyDetails({ model: null, cost_usd: null })).toEqual([]);
  });
});

describe('files in a message', () => {
  const file = (name: string, size = 3) => {
    const f = new File(['abc'], name, { lastModified: 1 });
    Object.defineProperty(f, 'size', { value: size });
    return f;
  };

  it('adds files once each, up to the limits, and says what it left out', () => {
    const a = file('a.pdf');
    expect(addFiles([], [a, file('a.pdf')])).toEqual({ files: [a], refused: [] }); // the same file twice
    const big = addFiles([a], [file('big.bin', FILE_MAX + 1)]);
    expect(big.files).toEqual([a]);
    expect(big.refused).toEqual(['big.bin is over 25 MB; a file can be up to 25 MB']);
    const many = addFiles([], Array.from({ length: FILES_MAX + 1 }, (_, i) => file(`${i}.txt`)));
    expect(many.files).toHaveLength(FILES_MAX);
    expect(many.refused).toEqual([`${FILES_MAX}.txt wasn’t added: a message takes up to ${FILES_MAX} files`]);
  });

  it('sends JSON without files, and a form with them', () => {
    expect(messageBody({ agent_id: 2, text: 'Hi' }, [])).toEqual({ agent_id: 2, text: 'Hi' });
    const a = file('a.pdf'), b = file('b.txt');
    const form = messageBody({ agent_id: 2, text: 'Hi' }, [a, b]) as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect([form.get('agent_id'), form.get('text')]).toEqual(['2', 'Hi']);
    expect(form.getAll('file').map((f) => (f as File).name)).toEqual(['a.pdf', 'b.txt']);
    // The notes you added, by vault and path: in JSON as a list, in a form as JSON text.
    const note = { id: 'x', vault_id: 3, path: 'Work/Team rituals.md', title: 'Team rituals' };
    expect(messageBody({ text: 'Hi' }, [], [note])).toEqual({ text: 'Hi', notes: [{ vault_id: 3, path: 'Work/Team rituals.md' }] });
    expect(JSON.parse((messageBody({ text: 'Hi' }, [a], [note]) as FormData).get('notes') as string)).toEqual([{ vault_id: 3, path: 'Work/Team rituals.md' }]);
    expect((messageBody({ text: 'Hi' }, [a]) as FormData).has('notes')).toBe(false);
    // The other items, by kind and id, beside them.
    const task = { kind: 'goal' as const, ref: 'g1', title: 'Plan the offsite' };
    expect(messageBody({ text: 'Hi' }, [], [note], [task])).toEqual({ text: 'Hi', notes: [{ vault_id: 3, path: 'Work/Team rituals.md' }], items: [{ kind: 'goal', id: 'g1' }] });
    expect(JSON.parse((messageBody({ text: 'Hi' }, [a], [], [task]) as FormData).get('items') as string)).toEqual([{ kind: 'goal', id: 'g1' }]);
    expect((messageBody({ text: 'Hi' }, [a], [], [task]) as FormData).has('notes')).toBe(false);
  });
});

describe('several chats at once', () => {
  const shown = ['e', 'd', 'c', 'b', 'a']; // the rows on screen, newest first

  it('Shift+click ticks the range from the last one ticked, over the rows showing, either way', () => {
    expect(range(shown, 'd', 'b')).toEqual(['d', 'c', 'b']);
    expect(range(shown, 'b', 'd')).toEqual(['d', 'c', 'b']);
    expect(range(shown, 'c', 'c')).toEqual(['c']);
    expect(range(shown, null, 'c')).toEqual(['c']);
    expect(range(shown, 'x', 'c')).toEqual(['c']); // the last one ticked no longer shows (an Archived hidden since)
    expect(range(shown, 'c', 'x')).toEqual([]);
    expect(range(['e', 'd'], 'e', 'a')).toEqual([]); // a row that doesn't show is never in it
  });

  it('a tick adds or takes away this row, or with Shift the range, in the order the rows show', () => {
    expect(pick([], shown, null, 'c', true, false)).toEqual(['c']);
    expect(pick(['c'], shown, 'c', 'a', true, true)).toEqual(['c', 'b', 'a']);
    expect(pick(['e', 'c', 'b', 'a'], shown, 'a', 'c', false, true)).toEqual(['e']);
    expect(pick(['e', 'c'], shown, 'c', 'e', false, false)).toEqual(['c']);
    expect(pick(['e', 'gone'], shown, null, 'd', true, false)).toEqual(['e', 'd']); // a row no longer showing drops out
  });

  it('archiving says what it did, and that a reply on its way lands in Archived', () => {
    const c = (title: string, turn: Conversation['turn'] = null) => ({ title, turn });
    expect(archiveSaid([c('Trip')], true)).toBe('Archived “Trip”');
    expect(archiveSaid([c('Trip', 'waiting')], true)).toBe('Archived “Trip”: its reply will land in Archived');
    expect(archiveSaid([c('Trip', 'failed')], true)).toBe('Archived “Trip”');
    expect(archiveSaid([c('A'), c('B', 'working')], true)).toBe('Archived 2 chats: replies on their way will land in Archived');
    expect(archiveSaid([c('A'), c('B')], false)).toBe('Unarchived 2 chats');
    expect(archiveSaid([c('A', 'working')], false)).toBe('Unarchived “A”');
  });

  it('a move says where to, and a group’s delete that its chats go to Ungrouped', () => {
    expect(moveSaid([{ title: 'Trip' }], 'Work')).toBe('Moved “Trip” to “Work”');
    expect(moveSaid([{ title: 'A' }, { title: 'B' }], null)).toBe('Moved 2 chats to Ungrouped');
    expect(groupDeleteAsked('Work', 7)).toEqual({ question: 'Delete the group “Work”?', detail: 'Its 7 chats move to Ungrouped; none is deleted.',
      action: 'Delete group' });
    expect(groupDeleteAsked('Work', 1).detail).toBe('Its chat moves to Ungrouped; it isn’t deleted.');
    expect(groupDeleteAsked('Work', 0).detail).toBe('It has no chats.');
  });

  it('says a level only a reply on its way brings as pending, in plain words', () => {
    expect(levelWords({ restricted: false, level: 'standard', level_settled: 'standard' })).toBe('');
    expect(levelWords({ restricted: true, level: 'restricted', level_settled: 'restricted' })).toBe('restricted');
    expect(levelWords({ restricted: true, level: 'private', level_settled: 'standard' }, 'Assistant')).toBe('private while Assistant answers');
    expect(levelWords({ restricted: true, level: 'private', level_settled: 'restricted' })).toBe('restricted · private while an agent answers');
    expect(levelWords({ restricted: true })).toBe('restricted'); // a server before level_settled
    expect(answering([{ state: 'done', author: 'Other' }, { state: 'working', author: 'Assistant' }])).toBe('Assistant');
    expect(answering([{ state: 'waiting', author: 'Other' }, { state: 'working', author: 'Assistant' }])).toBeUndefined();
  });
  it('a delete asks once, naming the chat or how many', () => {
    expect(deleteAsked([{ title: 'Trip' }])).toEqual({ question: 'Delete “Trip” for good, with all its messages and files?',
      detail: 'Its runs stay in the agent’s run log.', action: 'Delete chat' });
    expect(deleteAsked([{ title: 'A' }, { title: 'B' }, { title: 'C' }])).toEqual({
      question: 'Delete 3 chats for good, with all their messages and files?', detail: 'Their runs stay in the agents’ run logs.', action: 'Delete 3 chats' });
  });
});

describe('the grouped list', () => {
  // Newest first, as the list answers: c<n>, in group `g` (null: Ungrouped).
  const chat = (n: number, g: number | null): Conversation => ({ id: `c${n}`, agent_id: 1, agent: 'assistant', title: `Chat ${n}`, restricted: false,
    turn: null, archived_at: null, group_id: g, created_at: '', updated_at: '' });
  const group = (id: number, name: string, archived = 0): Group => ({ id, name, created_at: '', archived });
  const ids = (s: { rows: Conversation[] }) => s.rows.map((c) => c.id);
  const work = group(1, 'Work'), home = group(2, 'Home'), empty = group(3, 'Empty');
  // Ungrouped: c1, c2; Work: c3…c9 (seven); Home: c10.
  const list = [chat(1, null), chat(2, null), ...[3, 4, 5, 6, 7, 8, 9].map((n) => chat(n, 1)), chat(10, 2)];

  it('with no group, the list is Ungrouped alone, headless and whole, as before groups', () => {
    const many = Array.from({ length: 12 }, (_, i) => chat(i, null));
    const [only, ...rest] = sections(many, [], 3, { ungrouped: 'closed' }, true, null);
    expect(rest).toEqual([]);
    expect(only).toMatchObject({ key: 'ungrouped', headed: false, rest: 0, less: false, archived: 3 });
    expect(only.rows).toHaveLength(12);
  });

  it('puts Ungrouped first, then the groups in the server’s order, each its 5 newest and More with the rest', () => {
    const s = sections(list, [home, work, empty], 2, {}, false, null);
    expect(s.map((x) => [x.key, x.headed, x.state])).toEqual([['ungrouped', true, 'open'], ['2', true, 'open'], ['1', true, 'open'], ['3', true, 'open']]);
    expect(ids(s[0])).toEqual(['c1', 'c2']);
    expect(s[0].archived).toBe(2);
    expect(ids(s[2])).toEqual(['c3', 'c4', 'c5', 'c6', 'c7']);
    expect(SECTION_SHOWS).toBe(5);
    expect([s[2].rest, s[2].less]).toEqual([2, false]); // More (2)
    expect(s[3]).toMatchObject({ chats: [], rows: [], rest: 0, archived: 0 }); // an empty group: its header, "No chats"
  });

  it('More shows them all and becomes Less; a collapsed section is its header alone', () => {
    const [, w] = sections(list, [work], 0, { 1: 'all' }, false, null);
    expect(ids(w)).toEqual(['c3', 'c4', 'c5', 'c6', 'c7', 'c8', 'c9']);
    expect([w.rest, w.less]).toEqual([0, true]);
    const [u, closed] = sections(list, [work], 0, { 1: 'closed', ungrouped: 'closed' }, false, null);
    expect([ids(u), ids(closed), closed.rest]).toEqual([[], [], 0]);
    // Six, More opened: the one past the 5 shows, and Less with it.
    const six = sections(list.slice(0, 8), [work], 0, { 1: 'all' }, false, null)[1];
    expect([six.rows.length, six.less]).toEqual([6, true]);
  });

  it('leaves Ungrouped out once groups exist and it has no chats, live or archived', () => {
    const grouped = list.filter((c) => c.group_id !== null);
    expect(sections(grouped, [work, home], 0, {}, false, null).map((x) => x.key)).toEqual(['1', '2']);
    expect(sections(grouped, [work, home], 1, {}, false, null).map((x) => x.key)).toEqual(['ungrouped', '1', '2']); // its Archived (1)
  });

  it('on a phone starts the groups closed and Ungrouped open; one opened there stays open', () => {
    const s = sections(list, [work, home], 0, {}, true, null);
    expect(s.map((x) => [x.key, x.state, x.rows.length])).toEqual([['ungrouped', 'open', 2], ['1', 'closed', 0], ['2', 'closed', 0]]);
    expect(sections(list, [work, home], 0, { 2: 'open' }, true, null)[2]).toMatchObject({ state: 'open', rows: [chat(10, 2)] });
  });

  it('always shows the open chat’s row in its section, past the 5 or collapsed, remembering nothing new', () => {
    const remembered: Remembered = { 2: 'closed' };
    const s = sections(list, [work, home], 0, remembered, false, 'c9');
    expect(ids(s[1])).toEqual(['c3', 'c4', 'c5', 'c6', 'c7', 'c9']);
    expect(s[1].rest).toBe(2); // More (2): the chats past the 5, the open one among them
    expect(ids(sections(list, [work, home], 0, remembered, false, 'c10')[2])).toEqual(['c10']); // Home is collapsed
    expect(sections(list, [work, home], 0, remembered, false, 'c10')[2].state).toBe('closed');
    expect(remembered).toEqual({ 2: 'closed' });
  });

  it('keeps More or Less while a section has more than 5, the open chat sixth of six too: Less never goes from under the focus', () => {
    const six = list.slice(0, 8); // Work: c3…c8
    const all = sections(six, [work], 0, { 1: 'all' }, false, 'c8')[1];
    expect([all.rows.length, all.rest, all.less]).toEqual([6, 0, true]); // Less
    const open = sections(six, [work], 0, { 1: 'open' }, false, 'c8')[1];
    expect([ids(open), open.rest, open.less]).toEqual([['c3', 'c4', 'c5', 'c6', 'c7', 'c8'], 1, false]); // More (1), the same button
    expect(sections(list.slice(0, 7), [work], 0, { 1: 'open' }, false, null)[1].rest).toBe(0); // five: no More
  });

  it('shows a chat whose group the list doesn’t name in Ungrouped rather than nowhere', () => {
    expect(ids(sections([chat(1, 99), chat(2, 1)], [work], 0, {}, false, null)[0])).toEqual(['c1']);
  });

  it('remembers on the device by key, never a name, and drops the keys of groups no longer there', () => {
    const storage = (value: string | null) => ({ getItem: (k: string) => (k === SECTIONS_KEY ? value : null) });
    expect(SECTIONS_KEY).toBe('loam.chat.sections');
    expect(readSections(storage('{"ungrouped":"closed","1":"all","2":"open","3":"wide"}'))).toEqual({ ungrouped: 'closed', 1: 'all', 2: 'open' });
    for (const bad of [null, 'not json', '[1]', '"open"', 'null']) expect(readSections(storage(bad))).toEqual({});
    expect(prune({ ungrouped: 'closed', 1: 'all', 2: 'open', 7: 'closed' }, [work, home])).toEqual({ ungrouped: 'closed', 1: 'all', 2: 'open' });
    expect(prune({ 1: 'all' }, [])).toEqual({});
  });
});
