import { describe, expect, it } from 'vitest';
import { magicPacket, wakeTargets } from './wol';

describe('wol', () => {
  it('builds 6×0xFF then the MAC 16 times', () => {
    const p = magicPacket('d8:31:34:aa:bb:cc');
    expect(p).toHaveLength(102);
    expect([...p.slice(0, 6)]).toEqual([255, 255, 255, 255, 255, 255]);
    for (let i = 0; i < 16; i++) expect([...p.slice(6 + i * 6, 12 + i * 6)]).toEqual([0xd8, 0x31, 0x34, 0xaa, 0xbb, 0xcc]);
  });

  it('targets the /24 broadcast, the global broadcast and the TV itself', () => {
    expect(wakeTargets('192.168.1.66')).toEqual(['192.168.1.255', '255.255.255.255', '192.168.1.66']);
  });
});
