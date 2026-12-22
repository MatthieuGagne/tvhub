import { describe, expect, it } from 'vitest';
import { elapsedLabel } from './elapsed';

const start = '2026-12-21T10:00:00Z';
const T0 = Date.parse(start);

describe('elapsedLabel', () => {
  it('shows seconds under a minute and clamps clocks that are behind', () => {
    expect(elapsedLabel(start, T0)).toBe('0s');
    expect(elapsedLabel(start, T0 + 12_000)).toBe('12s');
    expect(elapsedLabel(start, T0 - 3_000)).toBe('0s');
  });

  it('shows minutes and seconds after a minute', () => {
    expect(elapsedLabel(start, T0 + 65_000)).toBe('1m 05s');
    expect(elapsedLabel(start, T0 + 600_000)).toBe('10m 00s');
  });

  it('returns an empty label without a valid start', () => {
    expect(elapsedLabel(null, T0 + 5_000)).toBe('');
    expect(elapsedLabel(undefined, T0 + 5_000)).toBe('');
    expect(elapsedLabel('not a date', T0 + 5_000)).toBe('');
  });

  it('accepts a numeric start timestamp', () => {
    expect(elapsedLabel(T0, T0 + 7_000)).toBe('7s');
  });
});
