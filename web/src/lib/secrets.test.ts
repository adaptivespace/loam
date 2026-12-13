import { describe, expect, it } from 'vitest';
import { nameProblem, removeWarning, type Secret } from './secrets';

const secret = (names: string[]): Secret => ({ name: 'CAL_URL', saved_at: '2026-11-26T10:00:00.000Z', readable: true, overridden: false,
  used_by: names.map((name, id) => ({ id, name })) });

describe('Settings → Secrets (ADR 0061)', () => {
  it('takes the names the server takes, and never repeats one that may be a pasted value', () => {
    expect(['CAL_URL', 'DAV_PASSWORD_2'].map(nameProblem)).toEqual([null, null]);
    expect(nameProblem('https://cal.example/feed?token=abc123')).not.toContain('abc123');
    expect([nameProblem('cal_url'), nameProblem('1ST'), nameProblem('X'.repeat(65))].every(Boolean)).toBe(true);
    expect(nameProblem('LOAM_TOTP_KEY')).toMatch(/loam’s own setting/);
    expect(nameProblem('CLAUDE_CODE_OAUTH_TOKEN')).toMatch(/Settings → Agents → Providers → Claude .* scripts\/claude-token\.sh/);
  });

  it('says what stops working before a removal', () => {
    expect(removeWarning(secret([]))).toBe('Remove CAL_URL? Nothing uses it.');
    expect(removeWarning(secret(['Work calendar', 'Home', 'Mail']))).toBe('Remove CAL_URL? Work calendar, Home and Mail use it, and will stop working until it’s saved again.');
  });
});
