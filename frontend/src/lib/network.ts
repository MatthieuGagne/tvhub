import { Network } from '@capacitor/network';
import { isNative } from './platform';

/**
 * True only when the phone's connection is cellular (not Wi-Fi, an unknown type, none, or the PC
 * browser). On mobile data the home TV is unreachable by definition, so the status poll reports
 * 'unreachable' without probing, re-discovery or the two-probe hold. The check runs every poll, so
 * the TV comes back on its own when the phone re-joins Wi-Fi. Note: `@capacitor/network` reports the
 * underlying transport, so a VPN tunneled over cellular reads 'cellular' here too.
 */
export async function isOnMobileData(): Promise<boolean> {
  if (!isNative()) return false;
  try {
    const status = await Network.getStatus();
    return status.connectionType === 'cellular';
  } catch {
    return false; // the platform couldn't answer: treat as unknown and keep the normal path
  }
}
