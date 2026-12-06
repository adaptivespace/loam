import { describe, expect, it } from 'vitest';
import { messagePara } from './messages';

describe('messagePara', () => {
  it('splits a message at blank lines and keeps each paragraph’s own breaks', () => {
    expect(messagePara('Hi Owner,\r\n\r\nLunch on Friday?\nAt noon.\n\n\n  \nAna')).toEqual(['Hi Owner,', 'Lunch on Friday?\nAt noon.', 'Ana']);
    expect(messagePara('<script>x()</script>')).toEqual(['<script>x()</script>']); // text, rendered as text
    expect(messagePara('\n\n')).toEqual([]);
  });
});
