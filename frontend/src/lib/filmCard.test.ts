import { describe, expect, it } from 'vitest';
import { SLOT_LABEL, availabilityBadge, initials, metaLine, rentalAction, rentalLine, scoreLine } from './filmCard';

describe('rentalAction', () => {
  const offer = { service_id: 'itunes', service_name: 'Apple TV Store', kind: 'buy' as const, price: 'CA$ 19.99', qualities: [], vf: false };

  it('names the TV app and price when the film opens on its page', () => {
    expect(rentalAction({ ...offer, kind: 'rent', tv: { service_id: 'prime', service_name: 'Prime Video', content_id: 'g' } })).toBe(
      'Rent on Prime Video · CA$ 19.99',
    );
  });

  it('says the app opens on its home when there is no film id', () => {
    expect(rentalAction({ ...offer, tv: { service_id: 'appletv', service_name: 'Apple TV', content_id: null } })).toBe(
      'Open Apple TV to buy · CA$ 19.99',
    );
  });
});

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

describe('rentalLine', () => {
  const rental = {
    service_id: 'itunes', service_name: 'Apple TV Store', kind: 'rent' as const, price: 'CA$ 6.99',
    qualities: ['HD', '4K'], vf: true, tv: null,
  };
  it('shows store, kind, price, qualities and VF', () => {
    expect(rentalLine(rental)).toBe('Apple TV Store · Rent · CA$ 6.99 · HD/4K · VF');
  });
  it('leaves out VF and an empty quality list', () => {
    expect(rentalLine({ ...rental, kind: 'buy', qualities: [], vf: false })).toBe('Apple TV Store · Buy · CA$ 6.99');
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

describe('scoreLine', () => {
  const base = {
    score: 87.4,
    taste_score: 73.6,
    vote_average: 7.8,
    ranker_fit: null,
  };
  it('renders the taste line before a model exists', () => {
    expect(scoreLine(base)).toBe('87 · taste 74 · ★7.8');
  });
  it('renders just the score for legacy items', () => {
    expect(
      scoreLine({
        score: 87,
        taste_score: null,
        vote_average: null,
        ranker_fit: null,
      }),
    ).toBe('87');
  });
  it('shows fit NN% for ranker-scored cards', () => {
    expect(scoreLine({ ...base, score: 83, ranker_fit: 82.6, taste_score: 82.6 }))
      .toBe('83 · fit 83% · ★7.8');
  });
});

describe('SLOT_LABEL', () => {
  it('labels each slot', () => {
    expect(SLOT_LABEL).toEqual({ new: 'New', gem: 'Gem', classic: 'Classic' });
  });
});
