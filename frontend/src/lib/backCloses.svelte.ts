import type { Nav } from './nav';

let appNav: Nav<unknown> | null = null;

/** The app's back stack, set once by App so screens can register what Back should close. */
export function useAppNav(nav: Nav<unknown>) {
  appNav = nav;
}

/**
 * Makes Android Back close a piece of open UI (menu, panel, form) instead of leaving the screen.
 * Call during component init; `isOpen` is tracked, `close` runs when Back is pressed while it is open.
 */
export function backCloses(isOpen: () => boolean, close: () => void) {
  let release: (() => void) | null = null;
  const done = () => {
    const r = release;
    release = null;
    r?.();
  };
  $effect(() => {
    if (!isOpen()) done();
    else if (!release && appNav) {
      release = appNav.openLayer(() => {
        release = null;
        close();
      });
    }
  });
  $effect(() => done); // unmounted while open
}
