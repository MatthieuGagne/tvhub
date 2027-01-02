import { describe, expect, it } from 'vitest';
import { normalizeTitle, titleMatches } from './textMatch';

describe('titleMatches', () => {
  it('matches ignoring case, accents and whitespace', () => {
    expect(titleMatches('Les Filles du Roy', 'filles')).toBe(true);
    expect(titleMatches('ÉTÉ 85', 'ete')).toBe(true);
    expect(titleMatches('Dune', '  dune  ')).toBe(true);
    expect(titleMatches('Dune', 'matrix')).toBe(false);
  });

  it('normalizes accents out of both sides', () => {
    expect(normalizeTitle('Été 85')).toBe('ete 85');
    expect(titleMatches('Crème', 'creme')).toBe(true);
  });

  it('empty query matches everything', () => {
    expect(titleMatches('Anything', '   ')).toBe(true);
  });
});
