import { describe, expect, it } from 'vitest';
import { MIN_PASSWORD, tooShort } from './password';

describe('a new password', () => {
  it('needs 12 characters, as the server does, and says so in a sentence', () => {
    expect(MIN_PASSWORD).toBe(12);
    expect(tooShort('eleven char')).toBe('Use at least 12 characters.');
    expect(tooShort('twelve chars')).toBe('');
  });
});
