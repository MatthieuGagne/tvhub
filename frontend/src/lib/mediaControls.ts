import { registerPlugin, type PluginListenerHandle } from '@capacitor/core';
import type { Session } from './api';

/** What the phone's media card needs from the open session (#171); null when nothing is open. */
export type CardSession = {
  title: string;
  year: number | null;
  /** Backdrop, else poster: the card is wide, so the backdrop crops better. */
  artwork_url: string | null;
  channel_id: string | null;
  runtime_s: number | null;
} | null;

interface MediaControlsPlugin {
  sync(options: { ip: string | null; media: boolean }): Promise<void>;
  update(options: { session: CardSession }): Promise<void>;
  addListener(event: 'openNowPlaying', fn: () => void): Promise<PluginListenerHandle>;
}

const MediaControls = registerPlugin<MediaControlsPlugin>('MediaControls');

export function cardSession(open: Session | null): CardSession {
  if (open === null) return null;
  return {
    title: open.title,
    year: open.year,
    artwork_url: open.backdrop_url ?? open.poster_url,
    channel_id: open.channel_id,
    runtime_s: open.runtime ? open.runtime * 60 : null,
  };
}

/** Android app only, after each foreground TV poll: starts the card while the TV plays media. */
export function syncMediaControls(ip: string | null, media: boolean): void {
  MediaControls.sync({ ip, media }).catch(() => {});
}

/** Android app only, after each session refresh: the film the card names when it matches. */
export function updateMediaControls(open: Session | null): void {
  MediaControls.update({ session: cardSession(open) }).catch(() => {});
}

/** Android app only: the user tapped the card. Delivered even when the tap cold-started the app. */
export function listenOpenNowPlaying(fn: () => void): Promise<PluginListenerHandle> {
  return MediaControls.addListener('openNowPlaying', fn);
}
