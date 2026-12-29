import { describe, expect, it } from 'vitest';
import { dropIndex, shiftFor, targetPosition } from './reorder';

describe('dropIndex', () => {
  // Card centres at 50, 150, 250, 350.
  const centres = [50, 150, 250, 350];

  it('stays put while the dragged card is over its own slot', () => {
    expect(dropIndex(centres, 1, 160)).toBe(1);
  });

  it('moves down once the card passes the next centre', () => {
    expect(dropIndex(centres, 1, 260)).toBe(2);
    expect(dropIndex(centres, 0, 999)).toBe(3);
  });

  it('moves up once the card passes the previous centre', () => {
    expect(dropIndex(centres, 2, 140)).toBe(1);
    expect(dropIndex(centres, 3, -50)).toBe(0);
  });
});

describe('shiftFor', () => {
  it('lifts the cards between the slots when moving down', () => {
    expect([0, 1, 2, 3].map((i) => shiftFor(i, 0, 2, 100))).toEqual([0, -100, -100, 0]);
  });

  it('pushes the cards between the slots down when moving up', () => {
    expect([0, 1, 2, 3].map((i) => shiftFor(i, 3, 1, 100))).toEqual([0, 100, 100, 0]);
  });

  it('leaves every card alone when nothing moves', () => {
    expect([0, 1, 2].map((i) => shiftFor(i, 1, 1, 100))).toEqual([0, 0, 0]);
  });
});

describe('targetPosition', () => {
  // A later page: absolute positions, not list indexes.
  const items = [{ position: 40 }, { position: 41 }, { position: 42 }];

  it('is the absolute position of the slot dropped on', () => {
    expect(targetPosition(items, 0, 2)).toBe(42);
    expect(targetPosition(items, 2, 0)).toBe(40);
  });

  it('is null for a drop on the starting slot', () => {
    expect(targetPosition(items, 1, 1)).toBeNull();
  });
});
