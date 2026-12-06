// Twin of the parser in loam/tags.py, so a title edit shows its new tags (badges, the filter) before the
// server answers. Both are tested against tests/tags_vectors.json.

// '#' then a letter, then letters, digits, '_' or '-'; not after a word character, '#', '/' or '&'.
const TOKEN = /(?<![\p{L}\p{N}_#/&])#(\p{L}[\p{L}\p{N}_-]*)/gu;
const NAME = /^#?(\p{L}[\p{L}\p{N}_-]*)$/u;

export const tagKey = (spelling: string) => spelling.toLowerCase();

/** Tag spellings in a title, first spelling per key, in order of appearance. */
export function parseTags(title: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const m of title.matchAll(TOKEN)) {
    if (!seen.has(tagKey(m[1]))) {
      seen.add(tagKey(m[1]));
      out.push(m[1]);
    }
  }
  return out;
}

/** Remove every #token for `key` from a title, with one adjacent space; nothing else changes. */
export function stripTag(title: string, key: string): string {
  let out = '';
  let last = 0;
  for (const m of title.matchAll(TOKEN)) {
    if (tagKey(m[1]) !== key) continue;
    let start = m.index!;
    let end = start + m[0].length;
    if (start > last && /[ \t]/.test(title[start - 1])) start -= 1;
    else if (end < title.length && /[ \t]/.test(title[end])) end += 1;
    out += title.slice(last, start);
    last = end;
  }
  return out + title.slice(last);
}

/** Typed text with its #tags pulled out: the title without the tokens (spaces tidied), and the tags, one
 *  per key. Repeats until none is left, since removing '#a' from '#a#b' makes '#b' a token. Text that is nothing
 *  but tags, or has none, comes back as typed: a goal needs a title. */
export function pullTags(text: string): { title: string; tags: string[] } {
  const tags: string[] = [];
  let title = text;
  for (let found = parseTags(title); found.length; found = parseTags(title)) {
    for (const t of found) {
      if (!tags.some((x) => tagKey(x) === tagKey(t))) tags.push(t);
      title = stripTag(title, tagKey(t));
    }
  }
  title = title.replace(/[ \t]{2,}/g, ' ').trim();
  return tags.length && title ? { title, tags } : { title: text, tags: [] };
}

/** A valid tag name typed by the user ('work' or '#work'), without the '#'; null when it isn't one. */
export function cleanTag(name: string): string | null {
  return NAME.exec(name.trim())?.[1] ?? null;
}

/** The tags a goal ends up with when its tag list becomes `names`: the title loses name tags left out. */
export function retag(title: string, names: string[]): { title: string; tags: string[] } {
  const wanted = new Set(names.map(tagKey));
  for (const t of parseTags(title)) if (!wanted.has(tagKey(t))) title = stripTag(title, tagKey(t));
  return { title, tags: names };
}
