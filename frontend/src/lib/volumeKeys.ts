import { registerPlugin, type PluginListenerHandle } from '@capacitor/core';

export type VolumeKey = 'VolumeUp' | 'VolumeDown';

interface VolumeKeysPlugin {
  setCapture(options: { on: boolean }): Promise<void>;
  addListener(event: 'volumeKey', fn: (data: { key: VolumeKey }) => void): Promise<PluginListenerHandle>;
}

const VolumeKeys = registerPlugin<VolumeKeysPlugin>('VolumeKeys');

/** Android app only: the phone's volume buttons call `press` while capture is on. */
export function listenVolumeKeys(press: (key: VolumeKey) => void): Promise<PluginListenerHandle> {
  return VolumeKeys.addListener('volumeKey', ({ key }) => press(key));
}

/** On only while the TV is connected; off, the buttons change the phone volume as usual. */
export function captureVolumeKeys(on: boolean): Promise<void> {
  return VolumeKeys.setCapture({ on });
}
