import { describe, expect, it, vi } from 'vitest';
import { takeResetToken, takeSetupToken, tokenOf } from './setuplink';

const TOKEN = 'fake-setup-token_'.padEnd(43, 'x'); // 43 characters, as loam.auth makes one; built here, no key-like literal

describe('the setup link', () => {
  it('takes the token from /setup#<token> and leaves the address bar at /', () => {
    const hist = { replaceState: vi.fn() };
    expect(takeSetupToken({ pathname: '/setup', hash: `#${TOKEN}` }, hist)).toBe(TOKEN);
    expect(hist.replaceState).toHaveBeenCalledWith(null, '', '/');
  });

  it('clears /setup with anything else after it too, and leaves every other address alone', () => {
    const hist = { replaceState: vi.fn() };
    for (const hash of ['', '#', '#short', '#/day', `#${TOKEN}<script>`]) expect(takeSetupToken({ pathname: '/setup', hash }, hist)).toBe('');
    expect(hist.replaceState).toHaveBeenCalledTimes(5);
    hist.replaceState.mockClear();
    expect(takeSetupToken({ pathname: '/', hash: `#${TOKEN}` }, hist)).toBe('');
    expect(takeSetupToken({ pathname: '/', hash: '#/settings' }, hist)).toBe('');
    expect(hist.replaceState).not.toHaveBeenCalled();
  });

  it('reads a pasted link or a pasted token, and nothing else', () => {
    expect(tokenOf(`  https://loam.example.org/setup#${TOKEN}\n`)).toBe(TOKEN);
    expect(tokenOf(TOKEN)).toBe(TOKEN);
    expect(tokenOf('https://loam.example.org/setup')).toBe('');
    expect(tokenOf('not a link at all')).toBe('');
  });
});

describe('a password reset link', () => {
  it('takes the token from /reset#<token>, says when /reset came without one, and leaves every other address alone', () => {
    const hist = { replaceState: vi.fn() };
    expect(takeResetToken({ pathname: '/reset', hash: `#${TOKEN}` }, hist)).toBe(TOKEN);
    expect(takeResetToken({ pathname: '/reset', hash: '#cut-sho' }, hist)).toBe('');
    expect(hist.replaceState).toHaveBeenNthCalledWith(2, null, '', '/');
    hist.replaceState.mockClear();
    expect(takeResetToken({ pathname: '/setup', hash: `#${TOKEN}` }, hist)).toBeNull();
    expect(takeResetToken({ pathname: '/', hash: '#/settings' }, hist)).toBeNull();
    expect(takeSetupToken({ pathname: '/reset', hash: `#${TOKEN}` }, hist)).toBe('');
    expect(hist.replaceState).not.toHaveBeenCalled();
  });
});
