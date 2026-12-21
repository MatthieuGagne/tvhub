import { api } from './api';
import { deviceByMac, mergeRemoteDevices } from './devices';

/** Pull backend devices into the local store. Backend wins durable fields; failures are silent. */
export async function syncDevices(): Promise<void> {
  try {
    mergeRemoteDevices(await api.devices());
  } catch {
    /* offline or unauthed: reconcile on the next load */
  }
}

/** Fire-and-forget push of one device's durable fields. */
export function pushDevice(mac: string): void {
  const d = deviceByMac(mac);
  if (!d) return;
  void api.upsertDevice(mac, { name: d.name, location: d.location, model: d.model }).catch(() => {});
}

export function pushForget(mac: string): void {
  void api.deleteDevice(mac).catch(() => {});
}
