import { describe, expect, it } from 'vitest';
import { connectBody } from './calendar';

const TYPED = { link: 'webcal://calendar.example.org/private-0123456789/basic.ics', server: ' https://caldav.example.org ', username: ' sam@example.org ',
  password: 'app-password-123', write: true };

describe('connecting your calendar from Settings → Setup', () => {
  it('sends a link as the secret of a read-only feed, and nothing of the account typed before', () => {
    expect(connectBody('link', TYPED, '123456')).toEqual({ kind: 'ics', config: {}, values: { url: TYPED.link }, permission: 'read', code: '123456' });
  });

  it('sends an account’s server and username as its settings and only its password as a secret', () => {
    const body = connectBody('account', TYPED, '123456');
    expect(body).toEqual({ kind: 'caldav', config: { url: 'https://caldav.example.org', username: 'sam@example.org' }, values: { password: TYPED.password },
      permission: 'read_write', code: '123456' });
    expect(JSON.stringify(body.config)).not.toContain(TYPED.password);
    expect(JSON.stringify(body)).not.toContain('private-0123456789'); // the link typed before switching isn't sent
  });

  it('reads only, unless “Let loam add events too” is ticked', () => {
    expect(connectBody('account', { ...TYPED, write: false }, '123456').permission).toBe('read');
  });
});
