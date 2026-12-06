import { describe, expect, it } from 'vitest';
import { HttpError } from './api';
import { codeAsked, FreshCode } from './freshcode.svelte';

const ASKED = 'Changing where loam sends a password or key needs the 6-digit code your authenticator app shows now.';

describe('A change that needs a fresh 6-digit code (ADR 0061)', () => {
  it('is asked for by the server, in its words, when none came or a wrong one did', () => {
    expect(codeAsked(new HttpError(400, 'code_required', ASKED))).toBe(ASKED);
    expect(codeAsked(new HttpError(400, 'invalid_code', 'That code doesn’t match.'))).toBe('That code doesn’t match.');
    expect(codeAsked(new HttpError(422, 'invalid', 'config.url: not a server'))).toBeNull();
    expect(codeAsked(new Error('offline'))).toBeNull();
  });

  it('is sent only once asked for, and forgotten once the change is made', () => {
    const fresh = new FreshCode();
    expect(fresh.with({ name: 'Work' })).toEqual({ name: 'Work' });
    expect(fresh.caught(new HttpError(422, 'invalid', 'no'))).toBe(false);
    expect([fresh.asked, fresh.tries]).toEqual(['', 0]);
    expect(fresh.caught(new HttpError(400, 'code_required', ASKED))).toBe(true);
    expect(fresh.tries).toBe(1);
    fresh.code = '123456';
    expect(fresh.with({ name: 'Work' })).toEqual({ name: 'Work', code: '123456' });
    expect(fresh.caught(new HttpError(400, 'invalid_code', 'That code doesn’t match.'))).toBe(true);
    expect([fresh.asked, fresh.code, fresh.tries]).toEqual(['That code doesn’t match.', '', 2]); // asked again, the field empty
    fresh.done();
    expect([fresh.asked, fresh.code, fresh.with({}), fresh.tries]).toEqual(['', '', {}, 2]);
  });
});
