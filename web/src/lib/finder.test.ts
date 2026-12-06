import { describe, expect, it } from 'vitest';
import type { Agent } from './agents';
import { act, addressing, closed, hits, itemTitle, label, marked, NOTE_TABS, opens, options, preview, putAgent, putNote, readableBy, readsKind, spoken, spotAt,
  TABS, type ItemHit, type NoteHit, type Option } from './finder';

const agent = (id: number, name: string, vaults: number[] = [], state: Agent['state'] = 'enabled') =>
  ({ id, name, state, description: '', vault_grants: vaults.map((vault_id) => ({ vault_id, level: 'read' })) }) as unknown as Agent;
const AGENTS = [agent(1, 'assistant', [3]), agent(2, 'Ben'), agent(3, 'asa', [], 'paused')];
const note = (vault_id: number, title: string): NoteHit => ({ vault_id, vault: vault_id === 3 ? 'Work' : 'Home', path: `Concepts/${title}.md`, title, snippet: [] });
const NOTES = [note(3, 'Team rituals'), note(4, 'Rituals for a remote team')];
const scoped = (id: number, name: string, scopes: string[]) => ({ ...agent(id, name), scopes }) as unknown as Agent;
const item = (kind: ItemHit['kind'], id: string, title: string, extra: Partial<ItemHit> = {}): ItemHit => ({ kind, id, title, snippet: [], ...extra });
const ITEMS = [item('article', 'a1', 'Rituals at work'), item('highlight', 'h1', 'Rituals at work', { snippet: ['', 'Rituals', ' keep a team'], document_id: 'a1' }),
  item('goal', 'g1', 'Plan the team ritual'), item('contact', 'c1', 'Rita Example')];
const shown = (o: Option) => (o.kind === 'agent' ? `@${o.agent.name}` : o.kind === 'note' ? `${o.note.title} ${o.readable}` : `${o.item.kind}:${o.item.id} ${o.readable}`);

describe('the @ finder', () => {
  it('opens on an @ typed at the start of the message or of a word, not inside one', () => {
    expect(opens('@', 1, true)).toBe(0);
    expect(opens('Compare it with @', 17, true)).toBe(16);
    expect(opens('line one\n@', 10, true)).toBe(9);
    expect(opens('me@', 3, true)).toBeNull(); // an address
    expect(opens('@assistant hi', 13, true)).toBeNull(); // the @ isn't what's before the caret: a whole text filled in
    expect(opens('Compare @', 9, false)).toBeNull(); // deleted back to an @: not typed
    expect([addressing('  @', 2), addressing('Compare @', 8)]).toEqual([true, false]);
  });

  it('lists the agents a name addresses, then the notes your search found, marked by whether the chosen agent may read them', () => {
    const all = options('all', 'as', AGENTS, NOTES, true, AGENTS[0]);
    expect(all.map(shown)).toEqual(['@assistant', 'Team rituals true', 'Rituals for a remote team false']); // asa is paused; Home isn't granted
    expect(options('notes', 'as', AGENTS, NOTES, true, AGENTS[0]).every((o) => o.kind === 'note')).toBe(true);
    expect(options('agents', 'as', AGENTS, NOTES, true, AGENTS[0]).map((o) => o.kind)).toEqual(['agent']);
    // Mid-message, a name addresses nothing: no agents, on any tab.
    expect(options('all', 'as', AGENTS, NOTES, false, AGENTS[0]).map((o) => o.kind)).toEqual(['note', 'note']);
    expect(options('agents', '', AGENTS, NOTES, false, null)).toEqual([]);
    // No agent chosen yet (a new chat before its @name): the server judges when you send.
    expect([readableBy(null, 4), readableBy(AGENTS[1], 3), readableBy(AGENTS[0], 3)]).toEqual([true, false, true]);
  });

  it('takes the notes and the other kinds from the search’s groups, in the tabs’ order, whatever order the groups come in', () => {
    const found = hits([{ kind: 'contact', hits: [{ id: 'c1', title: 'Rita Example', snippet: [] }] }, { kind: 'event', hits: [{ id: 9 }] },
      { kind: 'goal', hits: [{ id: 'g1', title: 'Plan the team ritual', snippet: [] }] }, { kind: 'note', hits: NOTES },
      { kind: 'highlight', hits: [{ id: 'h1', title: 'Rituals at work', snippet: [], document_id: 'a1' }] },
      { kind: 'article', hits: [{ id: 'a1', title: 'Rituals at work', snippet: [], book: true }] }]);
    expect(found.notes).toEqual(NOTES);
    expect(found.items.map((i) => `${i.kind}:${i.id}`)).toEqual(['article:a1', 'highlight:h1', 'goal:g1', 'contact:c1']); // no event: @ doesn't add one
    expect(found.items[0].book).toBe(true);
  });

  it('lists each kind under its own tab and all of them under All, each marked by whether the chosen agent reads that kind', () => {
    const lib = scoped(5, 'lib', ['reading']);
    const all = options('all', 'ri', AGENTS, NOTES, false, lib, ITEMS);
    expect(all.map(shown)).toEqual(['Team rituals false', 'Rituals for a remote team false', 'article:a1 true', 'highlight:h1 true', 'goal:g1 false',
      'contact:c1 false']);
    expect(options('notes', 'ri', AGENTS, NOTES, false, lib, ITEMS).map((o) => o.kind)).toEqual(['note', 'note']);
    expect(options('reader', 'ri', AGENTS, NOTES, false, lib, ITEMS).map(shown)).toEqual(['article:a1 true', 'highlight:h1 true']);
    expect(options('tasks', 'ri', AGENTS, NOTES, false, lib, ITEMS).map(shown)).toEqual(['goal:g1 false']);
    expect(options('contacts', 'ri', AGENTS, NOTES, false, lib, ITEMS).map(shown)).toEqual(['contact:c1 false']);
    expect(options('agents', 'as', AGENTS, NOTES, true, lib, ITEMS).map((o) => o.kind)).toEqual(['agent']);
    // Agents where the @ addresses the message: first in All, and never under the other kinds' tabs.
    expect(options('all', 'as', AGENTS, [], true, null, ITEMS).map((o) => o.kind)).toEqual(['agent', 'item', 'item', 'item', 'item']);
    expect(options('tasks', 'as', AGENTS, [], true, null, ITEMS).map((o) => o.kind)).toEqual(['item']);
    // Each row in All says what it is.
    expect(options('all', 'as', AGENTS, NOTES.slice(0, 1), true, null, [...ITEMS, item('article', 'b1', 'A book', { book: true })]).map(label))
      .toEqual(['Agent', 'Note', 'Article', 'Highlight', 'Task', 'Contact', 'Book']);
    expect(itemTitle(ITEMS[1])).toBe('Highlight in Rituals at work');
  });

  it('reads a kind by the scopes the server reads it by (search.kinds_for): contacts need read too; goals assigned count', () => {
    const kinds = (scopes: string[]) => (['article', 'highlight', 'goal', 'contact'] as const).filter((k) => readsKind(scoped(9, 'x', scopes), k));
    expect(kinds(['write'])).toEqual([]);
    expect(kinds(['reading'])).toEqual(['article', 'highlight']);
    expect(kinds(['assigned'])).toEqual(['goal']); // its reach is the server's to judge
    expect(kinds(['read'])).toEqual(['goal']);
    expect(kinds(['contacts'])).toEqual([]);
    expect(kinds(['read', 'contacts', 'reading'])).toEqual(['article', 'highlight', 'goal', 'contact']);
    expect(readsKind(null, 'contact')).toBe(true); // no agent chosen yet: the server judges when you send
  });

  it('marks the start of each word the query starts, any case, as the search matches', () => {
    expect(marked('Team rituals', 'team ri')).toEqual(['', 'Team', ' ', 'ri', 'tuals']);
    expect(marked('Rituals for a remote team', 'team ri')).toEqual(['', 'Ri', 'tuals for a remote ', 'team', '']);
    expect(marked('Decision log', 'ri')).toEqual(['Decision log']);
    expect(marked('Decision log', '')).toEqual(['Decision log']);
  });

  it('moves, switches tab, picks and closes with the keys', () => {
    const key = (k: string, shiftKey = false) => ({ key: k, shiftKey });
    expect(act(key('ArrowDown'), 2, 3, 'all')).toEqual({ do: 'move', to: 0 });
    expect(act(key('ArrowUp'), 0, 3, 'all')).toEqual({ do: 'move', to: 2 });
    expect(act(key('ArrowDown'), 0, 0, 'all')).toBeNull();
    expect(act(key('Tab'), 0, 3, 'all')).toEqual({ do: 'tab', to: 'notes' });
    expect(act(key('Tab'), 0, 3, 'agents')).toEqual({ do: 'tab', to: 'all' });
    expect(act(key('Tab', true), 0, 3, 'all')).toEqual({ do: 'tab', to: 'agents' });
    // All · Notes · Reader · Tasks · Contacts · Agents, and a passage's panel's own three.
    expect(TABS.map(([, name]) => name)).toEqual(['All', 'Notes', 'Reader', 'Tasks', 'Contacts', 'Agents']);
    expect(act(key('Tab'), 0, 3, 'notes')).toEqual({ do: 'tab', to: 'reader' });
    expect(act(key('Tab', true), 0, 3, 'agents')).toEqual({ do: 'tab', to: 'contacts' });
    expect(act(key('Tab'), 0, 3, 'notes', NOTE_TABS)).toEqual({ do: 'tab', to: 'agents' });
    expect(act(key('Enter'), 1, 3, 'all')).toEqual({ do: 'pick', keep: false });
    expect(act(key('Enter', true), 1, 3, 'notes')).toEqual({ do: 'pick', keep: true });
    expect(act(key('Enter'), 0, 0, 'all')).toEqual({ do: 'close', send: true }); // nothing to pick: back in the message, and sent
    expect(act(key('Enter', true), 0, 0, 'all')).toEqual({ do: 'close', send: false });
    expect(act(key('Escape'), 0, 3, 'all')).toEqual({ do: 'close', send: false });
    expect(act(key('a'), 0, 3, 'all')).toBeNull();
  });

  it('writes a picked note’s title where the @ was, several with ⇧↵, and a space once it closes', () => {
    const text = 'Also compare it with @ please';
    let got = putNote(text, spotAt(21), 'Team rituals');
    expect(got.text).toBe('Also compare it with Team rituals please');
    got = putNote(got.text, got.spot, 'Retro formats');
    expect(got.text).toBe('Also compare it with Team rituals, Retro formats please');
    expect(closed(got.text, got.spot, 'ignored')).toEqual({ text: got.text, caret: 49 });
    const atEnd = putNote('With @', spotAt(5), 'Team rituals');
    expect(closed(atEnd.text, atEnd.spot, '')).toEqual({ text: 'With Team rituals ', caret: 18 });
  });

  it('puts back what you typed when it closes with nothing picked, and an agent as completing @name always did', () => {
    expect(closed('Compare @', spotAt(8), 'team ri')).toEqual({ text: 'Compare @team ri', caret: 16 });
    expect(putAgent('@', spotAt(0), 'assistant')).toEqual({ text: '@assistant ', caret: 11 });
    expect(putAgent(' @ what is on?', spotAt(1), 'Ben')).toEqual({ text: '@Ben what is on?', caret: 5 });
  });

  it('picks an agent named in full once a space follows, where the @ addresses the message, so @name text typed in one go works', () => {
    expect(spoken('Assistant ', AGENTS, true)?.name).toBe('assistant');
    expect(spoken('assistant', AGENTS, true)).toBeNull(); // no space yet
    expect(spoken('assis ', AGENTS, true)).toBeNull(); // not a whole name
    expect(spoken('asa ', AGENTS, true)).toBeNull(); // paused
    expect(spoken('assistant ', AGENTS, false)).toBeNull(); // mid-message: a name addresses nothing
    expect(spoken(' ', AGENTS, true)).toBeNull();
    // A longer enabled name goes on after the space: the finder stays open, listing both.
    const more = [...AGENTS, agent(7, 'rv'), agent(8, 'RV two words'), agent(9, 'Ben extra', [], 'paused')];
    expect(spoken('rv ', more, true)).toBeNull();
    expect(options('agents', 'rv', more, [], true, null).map((o) => (o.kind === 'agent' ? o.agent.name : ''))).toEqual(['rv', 'RV two words']);
    expect(spoken('rv two words ', more, true)?.name).toBe('RV two words');
    expect(spoken('ben ', more, true)?.name).toBe('Ben'); // a paused longer name doesn't hold it back
  });

  it('previews a note by its first paragraph that isn’t a heading, and its length in words', () => {
    const text = '# Team rituals\n\nA ritual is a meeting with a job.\nThe weekly review reads the decision log first.\n\n## More\n\nLater.';
    expect(preview(text)).toEqual({ words: 20, lead: 'A ritual is a meeting with a job. The weekly review reads the decision log first.' });
    expect(preview('A ' + 'word '.repeat(100), 20).lead).toBe('A word word word wo…');
    expect(preview('')).toEqual({ words: 0, lead: '' });
  });
});
