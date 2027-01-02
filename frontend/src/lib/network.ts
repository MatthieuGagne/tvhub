import { Network } from '@capacitor/network';
import { isNative } from './platform';

/**
 * True only when the phone is on cellular data (not Wi-Fi, VPN, unknown, none, or the PC browser).
 * On mobile data the home TV is unreachable by definition, so the status poll reports 'unreachable'
 * without probing, re-discovery or the two-probe hold. Every other connection keeps the normal path.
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
