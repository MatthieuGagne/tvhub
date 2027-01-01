import { Capacitor } from '@capacitor/core';

export const isNative = (): boolean => Capacitor.isNativePlatform();

/** A mouse/trackpad is available as the primary input, so a pull gesture is not the only way to act. */
export const canHover = (): boolean =>
  typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia('(hover: hover)').matches;
