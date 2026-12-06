import { describe, expect, it } from 'vitest';
import vectors from '../../../tests/tags_vectors.json';
import { cleanTag, parseTags, pullTags, retag, stripTag } from './tags';

describe('tags (shared vectors)', () => {
  it.each(vectors.parse)('parse $title', (v) => {
    expect(parseTags(v.title)).toEqual(v.tags);
  });
  it.each(vectors.strip)('strip $key from $title', (v) => {
    expect(stripTag(v.title, v.key)).toBe(v.result);
  });
});

describe('tag names', () => {
  it('accepts a name with or without #, and only if it starts with a letter', () => {
    expect(cleanTag(' #work ')).toBe('work');
    expect(cleanTag('Assistant')).toBe('Assistant');
    expect(cleanTag('#15')).toBeNull();
    expect(cleanTag('two words')).toBeNull();
  });
  it('pullTags takes typed #tags out of the title', () => {
    expect(pullTags('Buy stamps #errands')).toEqual({ title: 'Buy stamps', tags: ['errands'] });
    expect(pullTags('#Work call  Anna #work #home 9:30')).toEqual({ title: 'call Anna 9:30', tags: ['Work', 'home'] });
    expect(pullTags('Fix C# build, step #3')).toEqual({ title: 'Fix C# build, step #3', tags: [] });
    expect(pullTags(' #errands ')).toEqual({ title: ' #errands ', tags: [] }); // nothing but tags: kept as typed
    expect(pullTags('Buy  milk ')).toEqual({ title: 'Buy  milk ', tags: [] }); // no tags: untouched
    expect(pullTags('#a#a x')).toEqual({ title: 'x', tags: ['a'] }); // stripping one can make the next a token
    expect(pullTags('#work#home call')).toEqual({ title: 'call', tags: ['work', 'home'] });
  });
  it('retag drops left-out name tags from the title and keeps the rest', () => {
    expect(retag('[Q014] Call mum #weekly #assistant', ['assistant', 'work'])).toEqual({ title: '[Q014] Call mum #assistant', tags: ['assistant', 'work'] });
  });
});
