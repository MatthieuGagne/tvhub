import { registerPlugin } from '@capacitor/core';

interface WakeOnLanPlugin {
  send(options: { data: string; hosts: string[]; port: number }): Promise<void>;
}

const WakeOnLan = registerPlugin<WakeOnLanPlugin>('WakeOnLan');
const WOL_PORT = 9;
const REPEATS = 3;
const REPEAT_GAP_MS = 300;

export function magicPacket(mac: string): Uint8Array {
  const bytes = mac.split(':').map((h) => parseInt(h, 16));
  const packet = new Uint8Array(102).fill(0xff);
  for (let i = 0; i < 16; i++) packet.set(bytes, 6 + i * 6);
  return packet;
}

/** The home LAN is a /24 (spec 2026-12-17 discovery); unicast to the TV too, in case broadcast is filtered. */
export function wakeTargets(ip: string): string[] {
  return [`${ip.split('.').slice(0, 3).join('.')}.255`, '255.255.255.255', ip];
}

/** Android app only: a few rounds of magic packets, UDP being lossy. */
export async function sendWake(mac: string, ip: string): Promise<void> {
  const data = btoa(String.fromCharCode(...magicPacket(mac)));
  const hosts = wakeTargets(ip);
  for (let i = 0; i < REPEATS; i++) {
    if (i) await new Promise((r) => setTimeout(r, REPEAT_GAP_MS));
    await WakeOnLan.send({ data, hosts, port: WOL_PORT });
  }
}
