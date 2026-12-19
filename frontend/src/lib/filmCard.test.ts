import { describe, expect, it } from 'vitest';
import { availabilityBadge, initials, metaLine } from './filmCard';

describe('initials', () => {
  it('takes the first letter of the first two words', () => {
    expect(initials('Wine Country')).toBe('WC');
    expect(initials('the man who would be king')).toBe('TM');
  });
  it('uses one letter for a one-word title', () => {
    expect(initials('Heat')).toBe('H');
  });
  it('skips punctuation-only words and handles accents', () => {
    expect(initials('Léon : The Professional')).toBe('LT');
  });
  it('returns an empty string for a blank title', () => {
    expect(initials('   ')).toBe('');
  });
});

describe('metaLine', () => {
  it('joins present parts with a middle dot', () => {
    expect(metaLine(['Animation', '82 min'])).toBe('Animation · 82 min');
  });
  it('drops null, empty and false parts', () => {
    expect(metaLine([null, '', false, '★ 4', undefined])).toBe('★ 4');
    expect(metaLine([])).toBe('');
  });
});

describe('availabilityBadge', () => {
  it('is absent when availability is unknown', () => {
    expect(availabilityBadge(null)).toBeNull();
  });
  it('says not on your services when the list is empty', () => {
    expect(availabilityBadge([])).toEqual({ text: 'Not on your services', ok: false });
  });
  it('lists services when available', () => {
    expect(availabilityBadge(['Tubi', 'Disney+'])).toEqual({ text: 'Tubi · Disney+', ok: true });
  });
});
