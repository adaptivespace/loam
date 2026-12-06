// A level has three names, Standard, Restricted and Private, and one meaning each, everywhere (docs/UI.md rule
// 26). This scans the user-facing sources, comments left out, for the old names and for "restricted" said of an agent.
import { readdirSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { LEVEL_MEANS, LEVEL_NAMES, SOURCE_LEVELS } from './agents';

const dir = (rel: string) => new URL(rel, import.meta.url);
const sources: [string, string][] = [
  ...readdirSync(dir('../components')).filter((f) => f.endsWith('.svelte')).map((f) => [`components/${f}`, readFileSync(dir(`../components/${f}`), 'utf8')] as [string, string]),
  ...readdirSync(dir('.')).filter((f) => f.endsWith('.ts') && !f.endsWith('.test.ts')).map((f) => [`lib/${f}`, readFileSync(dir(f), 'utf8')] as [string, string]),
];

/** The text without its comments: HTML ones, block ones and whole or trailing line ones (` // `, never a URL's `//`). */
const uncommented = (text: string) => text.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '')
  .split('\n').filter((l) => !l.trim().startsWith('//')).map((l) => l.replace(/\s\/\/\s.*$/, '')).join('\n');

const found = (pattern: RegExp) => sources.flatMap(([name, text]) => [...uncommented(text).matchAll(pattern)].map((m) => `${name}: ${m[0]}`));

describe('levels: three words, one meaning each', () => {
  it('names each level in the owner’s words, and only those', () => {
    expect(SOURCE_LEVELS.map((l) => LEVEL_NAMES[l])).toEqual(['Standard', 'Restricted', 'Private']);
    expect(LEVEL_MEANS).toEqual({
      private: 'Only you. Only agents cleared for private read it, and whatever they make goes only to you or to places only you read.',
      restricted: 'Sensitive, but others may read it. Agents that read it write only to restricted or private places, and send messages only to you.',
      standard: 'Not sensitive.',
    });
  });

  it('never names a level with an old word', () => {
    // a string, an option or a pill that is that word alone ("Open" alone is a button's, so only as a pill)
    expect(found(/(['"`>])\s*(Sensitive|Only you|Only me|Normal|Secret)\s*(?=['"`<])/g)).toEqual([]);
    expect(found(/class="pill[^"]*"[^>]*>\s*(Sensitive|Only you|Only me|Open|Normal|Secret)\s*</g)).toEqual([]);
    // the old pairs: "Private, only me", "Restricted, others too"
    expect(found(/\b(Private|Restricted|Standard|private|restricted|standard), (only (you|me)|others too)\b/g)).toEqual([]);
    // a level shown as its stored value (lowercase) where it stands alone: options and radios use LEVEL_NAMES
    expect(found(/SOURCE_LEVELS as l[^}]*}[^\n]*>\s*\{l\}\s*</g)).toEqual([]);
  });

  it('never says an agent is restricted: an agent has a clearance, a run a level', () => {
    // a source may be restricted ("Home mail is restricted"): only an agent said to be one is caught
    const agentRestricted = /\b(un)?restricted agents?\b|\bagents? (is|are) restricted\b|\brestricts (an|the) agent\b|\bmakes? (it|the agent) restricted\b|\bRestricted agents?\b|\brestricted by (its|their) access\b/g;
    expect(found(agentRestricted)).toEqual([]);
    for (const old of ['a restricted agent', 'an unrestricted agent', 'the agent is restricted', 'reading it restricts the agent', 'every agent restricted by its access'])
      expect(old.match(agentRestricted), old).not.toBeNull();
    for (const now of ['Home mail is restricted', 'example-org/infra is restricted: a run acts there only until it reads something above restricted', 'helper’s clearance is restricted'])
      expect(now.match(agentRestricted), now).toBeNull();
  });

  it('scans what it means to', () => {
    expect(sources.length).toBeGreaterThan(100);
    expect(found(/Who can see what/g).length).toBeGreaterThan(0);
    expect(uncommented('a // b\n// c\nhttps://x.example/ d')).toBe('a\nhttps://x.example/ d');
  });
});
