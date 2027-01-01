import { api, describe, type TouTvTitle } from './api';
import { tv } from './tv';

/** One "playing on TV" state shared by the TOU.TV segment and the "All" segment. */
class TouTvPlay {
  playing = $state<TouTvTitle | null>(null);
  busy = $state(false);
  error = $state<string | null>(null);
  keyError = $state<string | null>(null);

  async launch(title: TouTvTitle, tvDown: boolean) {
    if (tvDown) return;
    this.error = null;
    this.keyError = null;
    this.busy = true;
    try {
      await tv.toutvLaunch(title.kind, title.slug);
      this.playing = title;
    } catch (e) {
      this.error = describe(e);
    } finally {
      this.busy = false;
    }
  }

  /** Roku has no Stop key: Back leaves the player in TOU.TV; Home leaves the app. */
  async press(key: 'Back' | 'Home') {
    this.keyError = null;
    try {
      await tv.press(key);
      this.playing = null;
    } catch (e) {
      this.keyError = describe(e);
    }
  }

  dismiss() {
    this.playing = null;
  }
}

export const toutvPlay = new TouTvPlay();
