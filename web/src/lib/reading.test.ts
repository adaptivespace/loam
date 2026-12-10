import { describe, expect, it } from 'vitest';
import type { Highlight } from './highlights';
import { axisOf, byline, bylineParts, hintOf, kindLabel, knowledgeLabel, leadLine, listedKnowledge, locate, model, normalize, nudge, passageOf, reachedEnd, snap, spotOf, summaryOf, swiped, UNSCROLLED, unreadSaid, type KnowledgeState } from './reading';

// Two paragraphs, the second with an <em> inside (three text nodes) and source indentation.
const pieces = [
  { text: '\n  The first rule is to choose.  You cannot read\n everything.', block: 1 },
  { text: 'Most of what arrives deserves a ', block: 2 },
  { text: 'decision', block: 2 },
  { text: ': keep it, or “let it go”.', block: 2 },
];

describe('add to knowledge', () => {
  it('says what will lead: your highlights, or the article', () => {
    expect(leadLine(0)).toBe('No highlights, so the curator weighs the article itself.');
    expect(leadLine(1)).toBe('Your highlight leads. The rest of the article is context.');
    expect(leadLine(2)).toBe('Your 2 highlights lead. The rest of the article is context.');
  });

  it('labels a list row only while it waits or a run has it', () => {
    const at = (state: KnowledgeState['state']): KnowledgeState => ({ document_id: 'd', state, reason: '', queued_at: null, available: true, agents_exist: true, setup_complete: true });
    expect(knowledgeLabel('waiting')).toBe('Waiting for tonight');
    expect(knowledgeLabel('working')).toBe('Curator working');
    expect((['none', 'done', 'waiting', 'working'] as const).map((s) => listedKnowledge(at(s)))).toEqual([null, null, 'waiting', 'working']);
  });
});

describe('the text model', () => {
  const m = model(pieces);

  it('collapses whitespace, breaks blocks with a newline and keeps every other character', () => {
    expect(m.text).toBe('The first rule is to choose. You cannot read everything.\nMost of what arrives deserves a decision: keep it, or “let it go”.');
    expect(m.at.length).toBe(m.text.length);
  });

  it('maps each character back to its text node and offset', () => {
    const i = m.text.indexOf('decision');
    expect(m.at[i]).toEqual([2, 0]);
    expect(m.at[m.text.indexOf('choose')]).toEqual([0, 24]);
  });

  it('maps a position in a node to the model, whitespace to the next character', () => {
    expect(m.from[0][0]).toBe(0); // leading whitespace: the first character
    expect(m.from[2][0]).toBe(m.text.indexOf('decision'));
    expect(m.from[3][pieces[3].text.length]).toBe(m.text.length);
  });

  it('gives the passage between two positions', () => {
    const s = m.text.indexOf('deserves');
    expect(passageOf(m, s, s + 'deserves a decision'.length)?.text).toBe('deserves a decision');
    expect(passageOf(m, s + 19, s)?.text).toBe('deserves a decision'); // selected backwards
    expect(passageOf(m, 3, 4)).toBeNull(); // only a space
  });

  it('gives one exact passage across three paragraphs, joined by single spaces', () => {
    const three = model([
      { text: 'One ends here.  ', block: 1 },
      { text: '\n Two, ', block: 2 }, { text: 'whole', block: 2 }, { text: '.', block: 2 },
      { text: '“Three” begins', block: 3 }, { text: ' and goes on.', block: 3 },
    ]);
    const start = three.text.indexOf('ends');
    const end = three.text.indexOf(' and goes');
    expect(passageOf(three, start, end)?.text).toBe('ends here. Two, whole. “Three” begins');
    expect(passageOf(three, end, start)?.text).toBe('ends here. Two, whole. “Three” begins');
    expect(locate(three, 'ends here. Two, whole. “Three” begins')).toEqual([start, end]); // painted as one span
  });

  it('locates a passage whatever its whitespace, across inline elements, and keeps curly quotes curly', () => {
    expect(locate(m, '  deserves a\n decision: keep ')).toEqual([m.text.indexOf('deserves'), m.text.indexOf(' it, or')]);
    expect(locate(m, 'or “let it go”')).not.toBeNull();
    expect(locate(m, 'or "let it go"')).toBeNull();
    expect(locate(m, 'nowhere')).toBeNull();
  });

  it('finds a highlight made in Reader across paragraphs', () => {
    expect(locate(m, 'everything.\n\nMost of what')).toEqual([m.text.indexOf('everything.'), m.text.indexOf(' arrives')]);
  });

  it('picks, of a passage there twice, the one nearest the hint', () => {
    const twice = model([{ text: 'A sentence. Middle part here. A sentence.', block: 1 }]);
    expect(locate(twice, 'A sentence.')).toEqual([0, 11]);
    expect(locate(twice, 'A sentence.', 0.9)).toEqual([30, 41]);
    const h = { offset: 30 } as Highlight;
    expect(hintOf(h, twice)).toBeCloseTo(30 / 41);
    expect(hintOf({ offset: null } as Highlight, twice)).toBeNull();
  });

  it('takes you to a highlight by its passage, else only near where its offset says it is', () => {
    const at = (content: string, offset: number | null) => spotOf(m, { content, offset } as Highlight);
    expect(at('deserves a decision', 3)).toEqual({ at: locate(m, 'deserves a decision'), exact: true });
    expect(at('Not in loam’s copy', 20)).toEqual({ at: [20, 21], exact: false }); // a place to scroll to, not a span
    expect(at('Not in loam’s copy', 10_000)).toEqual({ at: [m.text.length - 1, m.text.length], exact: false }); // within the text
    expect(at('Not in loam’s copy', -5)).toEqual({ at: [0, 1], exact: false });
    expect(at('Not in loam’s copy', null)).toBeNull();
  });
});

describe('a selection snaps to clean edges', () => {
  /** What a selection from the first character of `from` to the end of `to` (else of `from`) in `t` becomes. */
  const snapped = (t: string, from: string, to = from) => {
    const at = snap(t, t.indexOf(from), t.indexOf(to) + to.length);
    return at && t.slice(...at);
  };
  const advice = '“Do the work early. Train while it\'s easy so you\'re ready when it\'s hard.” That was the advice.';

  it('moves an edge inside a word out to the word', () => {
    expect(snapped('Train while it is easy.', 'rain while')).toBe('Train while');
    expect(snapped('Train while it is easy.', 'Train whi')).toBe('Train while');
    expect(snapped('Train while it is easy.', 'ain whi')).toBe('Train while');
    expect(snapped("so you're ready", "'re ready")).toBe("you're ready"); // inside "you're": the word whole
    expect(snapped('it’s hard', '’s hard')).toBe('it’s hard');
  });

  it('gives Owner’s example without its stray closing quote', () => {
    expect(snapped(advice, 'Train', 'hard.”')).toBe('Train while it\'s easy so you\'re ready when it\'s hard.');
    expect(snapped(advice, 'rain', 'hard.”')).toBe('Train while it\'s easy so you\'re ready when it\'s hard.'); // a letter late too
    const straight = advice.replace('“', '"').replace('”', '"');
    expect(snapped(straight, 'Train', 'hard."')).toBe('Train while it\'s easy so you\'re ready when it\'s hard.');
  });

  it('takes in the opening mark just outside, and keeps both quotes when both are selected', () => {
    const t = 'She said “train while it’s easy” and left.';
    expect(snapped(t, 'train', 'easy”')).toBe('“train while it’s easy”');
    expect(snapped(t, '“train', 'easy”')).toBe('“train while it’s easy”');
    expect(snapped(t, '“train', 'easy')).toBe('“train while it’s easy”'); // its closing one just outside, the other way
    expect(snapped('Say "go" now.', '"go"')).toBe('"go"');
    expect(snapped('Say "go" now.', 'go"')).toBe('"go"');
  });

  it('drops a lone mark at an edge whose pair isn’t adjacent: curly, single, straight and brackets', () => {
    expect(snapped('“One. Two.” Three.', 'Two.”')).toBe('Two.');
    expect(snapped('“One. Two.” Three.', '“One.')).toBe('One.');
    expect(snapped('He wrote ‘one, two’ here.', 'two’')).toBe('two');
    expect(snapped('A (big, small) thing.', 'small)')).toBe('small');
    expect(snapped('A (big, small) thing.', '(big,')).toBe('big,');
    expect(snapped('A [see one, two] note.', 'two]')).toBe('two');
    expect(snapped('A (big, small) thing.', 'small')).toBe('small'); // nothing to balance: as it was
    expect(snapped('In (“quotes”) too.', 'quotes”)')).toBe('(“quotes”)'); // an inner pair first, then the brackets
  });

  it('keeps an apostrophe that ends a word', () => {
    expect(snapped('the students’ books', 'the students’')).toBe('the students’');
    expect(snapped("it's", "it's")).toBe("it's");
  });

  it('trims the edges’ whitespace and keeps the full stop that ends the last word', () => {
    expect(snapped('One. You cannot read everything. Two.', 'You', 'everything. ')).toBe('You cannot read everything.');
    expect(snapped('One.  You cannot read.', ' You', 'read.')).toBe('You cannot read.');
    expect(snapped('Wait, what? Yes!', 'Wait,')).toBe('Wait,');
    expect(snapped('Wait, what? Yes!', 'what?')).toBe('what?');
  });

  it('guesses nothing more: a start mid-sentence stays there; only whitespace is nothing', () => {
    expect(snapped('One two three four.', 'three')).toBe('three');
    expect(snap('a   b', 1, 3)).toBeNull();
    expect(snap('ab cd', 4, 1)).toEqual([0, 5]); // backwards, both edges mid-word
  });

  it('is what passageOf gives, across blocks too', () => {
    const m = model([{ text: 'One “ends', block: 1 }, { text: 'here.” Two', block: 2 }]);
    expect(passageOf(m, m.text.indexOf('nds'), m.text.indexOf('here.”') + 6)?.text).toBe('“ends here.”');
  });
});

describe('a passage’s edge nudged by a word', () => {
  const t = 'He said “Train while it’s easy so you’re ready when it’s hard.” Then she left.';
  const range = (p: string): [number, number] => [t.indexOf(p), t.indexOf(p) + p.length];
  const moved = (p: string, edge: 'start' | 'end', by: -1 | 1) => t.slice(...nudge(t, range(p), edge, by));
  const passage = 'Train while it’s easy so you’re ready when it’s hard.';

  it('moves the start a word either way', () => {
    expect(moved(passage, 'start', 1)).toBe('while it’s easy so you’re ready when it’s hard.');
    expect(moved('while it’s easy', 'start', -1)).toBe('Train while it’s easy');
  });

  it('moves the end a word either way, with the punctuation that ends it', () => {
    expect(moved(passage, 'end', -1)).toBe('Train while it’s easy so you’re ready when it’s');
    expect(moved('Train while it’s easy so you’re ready when it’s', 'end', 1)).toBe(`“${passage}”`); // its quote's opening just before: both
    expect(moved('while it’s easy so you’re ready when it’s', 'end', 1)).toBe(passage.slice(6)); // else its full stop, not the lone quote
    expect(moved('He', 'end', 1)).toBe('He said');
  });

  it('snaps as a selection does: a quote it reaches past takes its pair in', () => {
    expect(moved(passage, 'start', -1)).toBe('said “Train while it’s easy so you’re ready when it’s hard.”');
    expect(moved(passage, 'end', 1)).toBe('“Train while it’s easy so you’re ready when it’s hard.” Then');
  });

  it('stays when nothing would be left, or there’s no word that way', () => {
    expect(moved('Train', 'start', 1)).toBe('Train');
    expect(moved('Train', 'end', -1)).toBe('Train');
    expect(moved('He said', 'start', -1)).toBe('He said');
    expect(moved('she left.', 'end', 1)).toBe('she left.');
  });
});

describe('normalize', () => {
  it('collapses and trims, nothing else', () => expect(normalize('  a  b\n“c” ')).toBe('a b “c”'));
});

describe('a list item', () => {
  it('names the author and the site once', () => {
    expect(byline({ author: 'James Clear', site_name: 'James Clear' })).toBe('James Clear');
    expect(byline({ author: 'Ada Quill from The Weekly Margin', site_name: 'the weekly margin' })).toBe('Ada Quill from The Weekly Margin');
    expect(byline({ author: 'SwissCareer', site_name: 'Substack' })).toBe('SwissCareer · Substack');
    expect(byline({ author: 'Max Read', site_name: 'X' })).toBe('Max Read · X'); // whole words: the x in Max isn't X
    expect(bylineParts({ author: 'Brahim Bashir from Run the Business', site_name: 'substack.com' })).toEqual(['Brahim Bashir from Run the Business', 'substack.com']);
    expect(bylineParts({ author: 'James Clear', site_name: 'James Clear' })).toEqual(['James Clear']);
    expect(bylineParts({ author: null, site_name: 'substack.com' })).toEqual(['substack.com']);
    expect(bylineParts({ author: null, site_name: null })).toEqual([]);
    expect(byline({ author: null, site_name: 'example.org' })).toBe('example.org');
    expect(byline({ author: ' ', site_name: null })).toBe('');
  });

  it('drops a summary too short to say anything', () => {
    expect(summaryOf({ summary: '"…' })).toBe('');
    expect(summaryOf({ summary: '  Short.  ' })).toBe('');
    expect(summaryOf({ summary: 'We looked at 7,600 AI responses.' })).toBe('We looked at 7,600 AI responses.');
  });
});

describe('swiping a list item left', () => {
  it('settles the axis on the first movement past 8 px, a tie and anything mostly along the list a scroll', () => {
    expect(axisOf(5, 5)).toBeNull(); // not yet
    expect(axisOf(-9, 2)).toBe('x');
    expect(axisOf(3, -12)).toBe('y');
    expect(axisOf(-10, 10)).toBe('y');
    expect(axisOf(-10, 9)).toBe('x');
  });

  it('follows left only, no further than the item, and archives from 30% of its width', () => {
    expect(swiped(40, 300)).toEqual({ offset: 0, archives: false }); // to the right: nothing
    expect(swiped(-89, 300)).toEqual({ offset: -89, archives: false }); // snaps back
    expect(swiped(-90, 300)).toEqual({ offset: -90, archives: true });
    expect(swiped(-500, 300)).toEqual({ offset: -300, archives: true });
    expect(swiped(-10, 0).archives).toBe(false); // not laid out
  });
});

describe('a scroll to the article’s end', () => {
  const at = (top: number, gap: number) => ({ top, gap });

  it('opens the view when you scroll down to within 20 px of the end, whatever moves you there', () => {
    expect(reachedEnd(at(900, 30), at(915, 15), 20)).toBe(true); // a wheel, an arrow key, a finger's momentum
    expect(reachedEnd(at(0, 3000), at(3000, 0), 20)).toBe(true); // End's or a script's jump
    expect(reachedEnd(at(900, 30), at(912, 18), 20)).toBe(true);
    expect(reachedEnd(at(900, 40), at(915, 25), 20)).toBe(false); // down, but not there yet
  });

  it('opens nothing on a scroll that doesn’t go down, or doesn’t bring the end nearer', () => {
    expect(reachedEnd(at(915, 5), at(915, 5), 20)).toBe(false); // an event with no move
    expect(reachedEnd(at(900, 5), at(895, 10), 20)).toBe(false); // up, within the end
    expect(reachedEnd(at(1000, 40), at(960, 0), 20)).toBe(false); // clamped as the content shrank: up, the end nearer
    expect(reachedEnd(at(900, 5), at(1200, 5), 20)).toBe(false); // anchored as an image above loaded: down, no nearer
    expect(reachedEnd(at(900, 5), at(600, 5), 20)).toBe(false); // anchored as one above failed and hid
  });

  it('counts an article’s first scroll from its top: the open’s own scroll there opens nothing, a scroll down does', () => {
    expect(reachedEnd(UNSCROLLED, at(0, 300), 20)).toBe(false); // the open's own scroll to the top
    expect(reachedEnd(UNSCROLLED, at(290, 10), 20)).toBe(true); // every article has 300 px to scroll at least: a jump
  });
});

describe('kindLabel', () => {
  it('tags an article Article beside a book’s Book and an episode’s Podcast, by its category', () => {
    expect(kindLabel({ highlights_only: false })).toBe('Article');
    expect(kindLabel({ highlights_only: false, category: 'podcasts' })).toBe('Article');
    expect(kindLabel({ highlights_only: true, category: 'books' })).toBe('Book');
    expect(kindLabel({ highlights_only: true, category: 'podcasts' })).toBe('Podcast');
  });
});

describe('unreadSaid (docs/UI.md, Reader)', () => {
  it('counts the unread among the listed documents, with a + while more pages could hold others', () => {
    const docs = [{ opened: false }, { opened: true }, { opened: false }];
    expect(unreadSaid(docs, false)).toEqual({ n: '2', said: '2 unread' });
    expect(unreadSaid(docs, true)).toEqual({ n: '2+', said: '2+ unread' });
    expect(unreadSaid([], false)).toEqual({ n: '0', said: '0 unread' });
  });
  it('says nothing until the list is in', () => {
    expect(unreadSaid(null, false)).toBeNull();
  });
});
