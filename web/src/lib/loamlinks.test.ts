import { describe, expect, it } from 'vitest';
import { loamPage } from './loamlinks';

const here = new URL('https://loam.example.org/#/reader');

describe('loamPage', () => {
  it('is the page of a link to loam here', () => {
    expect(loamPage('https://loam.example.org/#/knowledge/3/Notes.md', here)).toBe('#/knowledge/3/Notes.md');
    expect(loamPage('HTTPS://LOAM.example.org/#/goals', here)).toBe('#/goals');
    expect(loamPage(' https://loam.example.org/#/goals ', here)).toBe('#/goals');
  });
  it('is null for any other address', () => {
    expect(loamPage('https://example.com/#/goals', here)).toBeNull();
    expect(loamPage('http://loam.example.org/#/goals', here)).toBeNull(); // another origin
    expect(loamPage('https://loam.example.org:8443/#/goals', here)).toBeNull();
    expect(loamPage('https://loam.example.org/ui/api/briefings/1/html', here)).toBeNull();
    expect(loamPage('https://loam.example.org/?x=1#/goals', here)).toBeNull();
    expect(loamPage('https://loam.example.org/', here)).toBeNull();
    expect(loamPage('https://loam.example.org/#heading', here)).toBeNull();
  });
  it('is null for a relative address or another scheme', () => {
    expect(loamPage('#/goals', here)).toBeNull();
    expect(loamPage('/#/goals', here)).toBeNull();
    expect(loamPage('mailto:owner@example.org', here)).toBeNull();
    expect(loamPage('javascript:location.hash="#/goals"', here)).toBeNull();
    expect(loamPage('', here)).toBeNull();
  });
});
