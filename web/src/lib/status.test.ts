import { describe, expect, it } from 'vitest';
import { healthChip, healthStatus } from './status';

describe('healthStatus (docs/UI.md rule 23)', () => {
  it('maps the five healths onto the four states', () => {
    expect(healthStatus('ok')).toBe('ok');
    expect(healthStatus('needs_attention')).toBe('attention');
    expect(healthStatus('disabled')).toBe('off');
    expect(healthStatus('warning')).toBe('failed');
    expect(healthStatus('failing')).toBe('failed');
  });
});

describe('healthChip', () => {
  it('names a synced integration by its health', () => {
    expect(healthChip({ health: 'needs_attention', synced: true, syncing: false }))
      .toEqual({ status: 'attention', label: 'Needs attention', hollow: false, pulsing: false });
  });
  it('is hollow before the first sync, and says so', () => {
    expect(healthChip({ health: 'ok', synced: false, syncing: false })).toMatchObject({ label: 'Not synced yet', hollow: true });
  });
  it('is never hollow when disabled: off is off', () => {
    expect(healthChip({ health: 'disabled', synced: false, syncing: false })).toMatchObject({ status: 'off', label: 'Disabled', hollow: false });
  });
  it('pulses while a sync runs', () => {
    expect(healthChip({ health: 'failing', synced: true, syncing: true })).toMatchObject({ status: 'failed', label: 'Syncing…', pulsing: true });
  });
});
