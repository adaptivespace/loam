import { describe, expect, it } from 'vitest';
import { codesText, usedCodeNotice } from './recovery';

// Obvious fakes, made here: the scan (gitleaks) sees no code-like literal
const fake = (n: number) => `fake-code-${String(n).padStart(4, '0')}`;

describe('recovery codes, put into words for keeping', () => {
  it('names the instance and the day, says what they are for and how a new set ends them, then lists them all', () => {
    const codes = Array.from({ length: 10 }, (_, n) => fake(n));
    const text = codesText(codes, 'loam.example.org', new Date('2026-11-19T21:30:00Z'));
    const lines = text.split('\n');
    expect(lines[0]).toBe('loam recovery codes for loam.example.org, made 2026-11-19');
    expect(lines[1]).toMatch(/works once: with your password, in place of the 6-digit code/);
    expect(lines[2]).toMatch(/Settings → Sign-in and devices ends these/);
    expect(lines.slice(4, 14)).toEqual(codes);
    expect(text.endsWith('\n')).toBe(true);
  });

  it('after a code let you in: how many are left, plainly, and that a new authenticator comes first', () => {
    expect(usedCodeNotice(9)).toBe('You logged in with a recovery code: 9 are left. If you lost your phone, set up a new authenticator first: Settings → Sign-in and devices says how.');
    expect(usedCodeNotice(1)).toBe('You logged in with a recovery code: 1 is left. If you lost your phone, set up a new authenticator first: Settings → Sign-in and devices says how.');
    expect(usedCodeNotice(0)).toBe('That was your last recovery code. If you lost your phone, set up a new authenticator first: Settings → Sign-in and devices says how.');
  });
});
