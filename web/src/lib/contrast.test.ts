// Text on loam's backgrounds passes WCAG 4.5:1, in both themes. Read from app.css itself,
// so a token edit that drops a pair below 4.5:1 fails here.
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');

/** The custom properties declared in the first rule with this selector. */
function block(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no ${selector} in app.css`);
  const body = css.slice(start, css.indexOf('\n}', start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

const light = block(':root');
const themes = { light, dark: { ...light, ...block(":root[data-theme='dark']") } };

/** A token's colour as [r, g, b] 0–255: a hex value, or var() of another token, followed. */
function rgb(tokens: Record<string, string>, name: string, seen = 0): [number, number, number] {
  const v = tokens[name];
  if (v === undefined || seen > 5) throw new Error(`${name} isn't a colour token`);
  const ref = v.match(/^var\((--[\w-]+)\)$/);
  if (ref) return rgb(tokens, ref[1], seen + 1);
  const hex = v.match(/^#([0-9a-f]{6})$/i);
  if (!hex) throw new Error(`${name}: ${v} isn't an opaque hex colour, which a text or background token must be`);
  return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)) as [number, number, number];
}

/** A colour at alpha `a` over an opaque one, as the browser composites them (and as color-mix with transparent does). */
const mix = (top: number[], a: number, under: number[]) => under.map((c, i) => c * (1 - a) + top[i] * a) as [number, number, number];

/** A translucent token (`rgb(r g b / a)`, as --hover is) laid over an opaque token, or over a colour already composited. */
function over(tokens: Record<string, string>, top: string, under: string | [number, number, number]): [number, number, number] {
  const m = tokens[top]?.match(/^rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\)$/);
  if (!m) throw new Error(`${top}: ${tokens[top]} isn't rgb(r g b / a)`);
  return mix([m[1], m[2], m[3]].map(Number), Number(m[4]), typeof under === 'string' ? rgb(tokens, under) : under);
}

const luminance = ([r, g, b]: number[]) => {
  const c = (x: number) => (x / 255 <= 0.03928 ? x / 255 / 12.92 : ((x / 255 + 0.055) / 1.055) ** 2.4);
  return 0.2126 * c(r) + 0.7152 * c(g) + 0.0722 * c(b);
};

function ratio(a: [number, number, number], b: [number, number, number]): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** A fill as it shows: an opaque token, or a translucent one (dark's highlight) laid over `under`. */
const fill = (tokens: Record<string, string>, name: string, under: string) =>
  tokens[name]?.startsWith('rgb(') ? over(tokens, name, under) : rgb(tokens, name);

// §8's pairs (--ink-3 on --bg and --surface, --paper-muted on --paper), plus every text step on every background it sits
// on, --raised (menus, popovers) included. The gold (--paper-accent) is no text: it's held to 3:1 below.
const PAIRS: [string, string][] = [
  ...['--ink', '--ink-2', '--ink-3'].flatMap((t) => ['--bg', '--surface', '--raised'].map((b) => [t, b] as [string, string])),
  ['--paper-ink', '--paper'], ['--paper-muted', '--paper'],
  ['--accent-ink', '--accent'], // a primary button's label (.btn.primary)
  ...['--bg', '--surface', '--raised'].map((b) => ['--accent', b] as [string, string]), // a link, a flag: the accent as text
  ...['--bg', '--surface', '--raised'].map((b) => ['--ok', b] as [string, string]), // a check or a sync that went well (IntegrationPage)
];

describe('text contrast (WCAG AA, 4.5:1)', () => {
  it('computes ratios as WCAG does', () => {
    expect(ratio([0, 0, 0], [255, 255, 255])).toBeCloseTo(21, 5);
    expect(ratio([0x85, 0x87, 0x8e], [0xf5, 0xf5, 0xf3])).toBeCloseTo(3.29, 2); // §8's table: the old light --ink-3 on --bg
  });
  for (const [theme, tokens] of Object.entries(themes)) {
    it.each(PAIRS)(`${theme}: %s on %s`, (text, background) => {
      expect(ratio(rgb(tokens, text), rgb(tokens, background))).toBeGreaterThanOrEqual(4.5);
    });
    it.each(['--bg', '--surface'])(`${theme}: every text step on a hovered row over %s`, (background) => {
      for (const text of ['--ink', '--ink-2', '--ink-3']) expect(ratio(rgb(tokens, text), over(tokens, '--hover', background))).toBeGreaterThanOrEqual(4.5);
    });
    // The open briefing's row on Daily: its day in --ink, its time and word ("held", "failed") in --ink-2.
    it(`${theme}: the text of the open briefing's row`, () => {
      for (const text of ['--ink', '--ink-2']) expect(ratio(rgb(tokens, text), over(tokens, '--accent-soft', '--bg'))).toBeGreaterThanOrEqual(4.5);
    });
    // A selected or picked one-line row (a done agent task) in a focused or unfocused column: its time, parent and
    // agent turn --ink-2 there, as --ink-3 at that size doesn't keep 4.5:1 on the tint.
    it.each(['--bg', '--surface'])(`${theme}: the small text of a selected one-line row over %s`, (background) => {
      expect(ratio(rgb(tokens, '--ink-2'), over(tokens, '--accent-soft', background))).toBeGreaterThanOrEqual(4.5);
    });
    // The accent as text on its own tint (a picked chip, a flag on --accent-soft).
    it.each(['--bg', '--surface'])(`${theme}: the accent as text on its tint over %s`, (background) => {
      expect(ratio(rgb(tokens, '--accent'), over(tokens, '--accent-soft', background))).toBeGreaterThanOrEqual(4.5);
    });
    // A highlighted passage: the article's ink on the mark, opaque in light, the gold's tint over the paper in dark.
    it(`${theme}: the text of a highlight`, () => {
      expect(ratio(rgb(tokens, '--paper-ink'), fill(tokens, '--paper-mark', '--paper'))).toBeGreaterThanOrEqual(4.5);
    });
    // A highlight you were taken to, for a moment: the article's ink on its flash, a visible step past the mark.
    it(`${theme}: the text of a highlight's flash`, () => {
      const flash = fill(tokens, '--paper-flash', '--paper');
      expect(ratio(rgb(tokens, '--paper-ink'), flash)).toBeGreaterThanOrEqual(4.5);
      expect(ratio(flash, fill(tokens, '--paper-mark', '--paper'))).toBeGreaterThanOrEqual(1.2);
    });
    // A note under a highlight: the page's ink on the note's tint over the paper.
    it(`${theme}: a highlight's note`, () => {
      expect(ratio(rgb(tokens, '--paper-ink'), over(tokens, '--paper-note', '--paper'))).toBeGreaterThanOrEqual(4.5);
    });
    // A notice that needs you (.notice.warn, app.css): the amber as text on its own tint, over every ground.
    it.each(['--bg', '--surface', '--raised'])(`${theme}: --warn on its notice's tint over %s`, (background) => {
      expect(ratio(rgb(tokens, '--warn'), over(tokens, '--warn-soft', background))).toBeGreaterThanOrEqual(4.5);
    });
    // An invisible character's marker (VisibleText) on a skill's added or removed line (SkillChanges): the amber on its
    // tint laid on the diff's --surface under it, not on the line's tint, where light falls just short (4.48:1, 4.49:1).
    it.each(['added', 'removed'])(`${theme}: --warn on an invisible character's marker on a diff line, %s`, (kind) => {
      const surface = rgb(tokens, '--surface');
      const line = kind === 'added' ? over(tokens, '--accent-soft', '--surface') : mix(rgb(tokens, '--danger'), 0.08, surface);
      const ground = over(tokens, '--warn-soft', mix(surface, 1, line)); // the line, the marker's opaque --surface, then its tint
      expect(ratio(rgb(tokens, '--warn'), ground)).toBeGreaterThanOrEqual(4.5);
    });
    // The Reader's selected item on --bg: its title is --ink, its summary and meta line --ink-2.
    it(`${theme}: the text of a selected row`, () => {
      for (const text of ['--ink', '--ink-2']) expect(ratio(rgb(tokens, text), over(tokens, '--selected', '--bg'))).toBeGreaterThanOrEqual(4.5);
    });
  }
});

// Delete on the ink (the note page's ⋯, InkMenu over --ink): its colour and the menu's focus fill read from the
// components, so an edit to either is held here. Over 4.5:1 plain and focused, and red enough to read as one: no more
// than 8:1 plain (the 20% it had gave 10.5:1 and 11.4:1, all but the ink's own text colour). At 40%: light #dda4a9,
// 7.37:1 and 5.34:1 focused; dark #6c393d, 7.59:1 and 5.88:1.
describe('Delete on the ink menu', () => {
  const read = (file: string) => readFileSync(new URL(`../components/${file}`, import.meta.url), 'utf8');
  const danger = read('Knowledge.svelte').match(/\.menu-room \.danger \{ color: color-mix\(in srgb, var\(--danger\) (\d+)%, var\(--bg\)\); \}/);
  const focus = read('InkMenu.svelte').match(/\[role=menuitem\]:is\(:hover, :focus-visible\)\) \{ background: rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\); \}/);
  for (const [theme, tokens] of Object.entries(themes)) {
    it(`${theme}: on the ink and on its focus`, () => {
      expect(danger, '.menu-room .danger in Knowledge.svelte').not.toBeNull();
      expect(focus, 'the menu item focus fill in InkMenu.svelte').not.toBeNull();
      const ink = rgb(tokens, '--ink');
      const text = mix(rgb(tokens, '--danger'), Number(danger![1]) / 100, rgb(tokens, '--bg'));
      const focused = mix(focus!.slice(1, 4).map(Number), Number(focus![4]), ink);
      expect(ratio(text, ink)).toBeGreaterThanOrEqual(4.5);
      expect(ratio(text, ink)).toBeLessThanOrEqual(8);
      expect(ratio(text, focused)).toBeGreaterThanOrEqual(4.5);
    });
  }
});

// WCAG 1.4.11 asks 3:1 of a state's fill, which no fill with 4.5:1 text on it reaches here (app.css, --selected). The
// selected row is as close as the text allows, and a visible step past a hovered one, so the two never look alike.
describe('a selected row against a hovered one', () => {
  for (const [theme, tokens] of Object.entries(themes)) {
    it(`${theme}`, () => {
      const selected = over(tokens, '--selected', '--bg');
      expect(ratio(selected, rgb(tokens, '--bg'))).toBeGreaterThanOrEqual(1.4);
      expect(ratio(selected, over(tokens, '--hover', '--bg'))).toBeGreaterThanOrEqual(1.3);
    });
  }
});

// WCAG 1.4.11: the gold marks your reading but is never text: an edge, an icon, a focus ring in a note. 3:1 on the
// paper it's drawn on.
describe('the gold against the paper (non-text, 3:1)', () => {
  for (const [theme, tokens] of Object.entries(themes)) {
    it(`${theme}`, () => {
      expect(ratio(rgb(tokens, '--paper-accent'), rgb(tokens, '--paper'))).toBeGreaterThanOrEqual(3);
    });
    // A highlight's edge (the mockup's #f0d97a is 1.3:1) is what tells it apart: its stripe in a list, a
    // changed line in a note's conflict, a quote's rail in a note. 3:1 at rest, and a visible step deeper while its
    // highlight is open or pointed at. Dark's is the gold's tint over its paper.
    it(`${theme}: a highlight's edge, at rest and open`, () => {
      const [rest, on] = ['--paper-mark-edge', '--paper-mark-edge-on'].map((t) => ratio(fill(tokens, t, '--paper'), rgb(tokens, '--paper')));
      expect(rest).toBeGreaterThanOrEqual(3);
      expect(on).toBeGreaterThanOrEqual(rest * 1.3);
    });
  }
});
