// In-app back stack on top of browser history. Every screen the user moves to, and every open menu, panel or
// form ("layer"), is one history entry; Android Back (MainActivity -> WebView.goBack()) pops it. Screens are
// restored from our own copy of the stack, which is also saved so a relaunch rebuilds it.

type Entry<S> = { screen: S; scroll: number; layer?: number };

declare global {
  interface Window {
    /** Android Back, called by MainActivity: goes back one entry, or returns false at the first screen. */
    tvhubBack?: () => boolean;
  }
}

export type Nav<S> = {
  /** The screen on top, after any saved stack was rebuilt. */
  top(): S;
  /** Entries above the first screen, layers included. */
  depth(): number;
  /** Remembers the current scroll position for when Back returns here; call before changing the screen. */
  saveScroll(): void;
  push(screen: S): Promise<void>;
  replace(screen: S): Promise<void>;
  back(): Promise<void>;
  backToRoot(): Promise<void>;
  /** Adds an entry that Back closes by calling `onBack`; the returned function closes it from the UI instead. */
  openLayer(onBack: () => void): () => void;
  /** Resolves once queued history changes are done. */
  idle(): Promise<void>;
  dispose(): void;
};

const POP_TIMEOUT_MS = 1000;
const SCROLL_WAIT_MS = 1500;

export function createNav<S>(opts: {
  root: S;
  onRestore: (screen: S) => void;
  storage?: Storage | null;
  key?: string;
  /** Screens saved by another app version are dropped: their shape may no longer match what this build renders. */
  version?: string;
}): Nav<S> {
  const { onRestore, storage = null, key = 'tvhub.nav', version = '' } = opts;
  const live = new Map<number, () => void>();
  let stack: Entry<S>[] = [];
  let seq = 0;
  let queue: Promise<void> = Promise.resolve();
  let popDone: (() => void) | null = null;

  const state = (index: number) => ({ navIndex: index });

  function save() {
    if (!storage) return;
    const screens = stack.filter((e) => e.layer === undefined).map(({ screen, scroll }) => ({ screen, scroll }));
    storage.setItem(key, JSON.stringify({ version, screens }));
  }

  function load(): Entry<S>[] {
    try {
      const saved = JSON.parse(storage?.getItem(key) ?? 'null') as { version?: unknown; screens?: unknown } | null;
      if (saved?.version !== version || !Array.isArray(saved.screens)) return [];
      return saved.screens as Entry<S>[];
    } catch {
      return [];
    }
  }

  function screenIndex(): number {
    for (let i = stack.length - 1; i > 0; i--) if (stack[i].layer === undefined) return i;
    return 0;
  }

  function enqueue(op: () => void | Promise<void>): Promise<void> {
    const run = queue.then(op);
    queue = run.catch(() => {});
    return run;
  }

  // Runs a history traversal and waits for its popstate (or gives up, so the queue never stalls).
  // (Promise.withResolvers is outside the project's ES2022 lib target.)
  function traverse(go: () => void): Promise<void> {
    return new Promise((resolve) => {
      const timer = setTimeout(done, POP_TIMEOUT_MS);
      function done() {
        clearTimeout(timer);
        popDone = null;
        resolve();
      }
      popDone = done;
      go();
    });
  }

  function pushEntry(entry: Entry<S>) {
    stack.push(entry);
    history.pushState(state(stack.length - 1), '');
    save();
  }

  function restoreScroll(y: number) {
    const until = performance.now() + SCROLL_WAIT_MS;
    const step = () => {
      const tallEnough = document.documentElement.scrollHeight >= y + window.innerHeight;
      if (tallEnough || performance.now() > until) window.scrollTo(0, y);
      else requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function onPop(event: PopStateEvent) {
    const index = (event.state as { navIndex?: unknown } | null)?.navIndex;
    if (typeof index !== 'number' || index >= stack.length) {
      popDone?.();
      return;
    }
    const before = screenIndex();
    const removed = stack.splice(index + 1);
    for (const entry of removed.reverse()) {
      if (entry.layer === undefined) continue;
      const onBack = live.get(entry.layer);
      live.delete(entry.layer);
      onBack?.();
    }
    save();
    const after = screenIndex();
    if (after !== before) {
      onRestore(stack[after].screen);
      restoreScroll(stack[after].scroll);
    }
    const top = stack[stack.length - 1];
    if (top.layer !== undefined && !live.has(top.layer)) {
      // A layer whose screen was left (e.g. a menu under an opened film): nothing to close, keep going back.
      void enqueue(() => traverse(() => history.back()));
    }
    popDone?.();
  }

  function onHide() {
    if (document.visibilityState !== 'hidden') return;
    stack[screenIndex()].scroll = window.scrollY;
    save();
  }

  // Rebuild: reuse the entries of a reloaded page, else recreate the saved stack in this fresh history.
  const saved = load();
  const current = (history.state as { navIndex?: unknown } | null)?.navIndex;
  stack = saved.length > 0 ? saved : [{ screen: opts.root, scroll: 0 }];
  if (current !== stack.length - 1) {
    history.replaceState(state(0), '');
    for (let i = 1; i < stack.length; i++) history.pushState(state(i), '');
  }
  if (saved.length > 0) restoreScroll(stack[stack.length - 1].scroll);
  save();
  window.addEventListener('popstate', onPop);
  document.addEventListener('visibilitychange', onHide);

  return {
    top: () => stack[screenIndex()].screen,
    depth: () => stack.length - 1,
    saveScroll() {
      stack[screenIndex()].scroll = window.scrollY;
      save();
    },
    push: (screen) =>
      enqueue(() => {
        pushEntry({ screen, scroll: 0 });
        window.scrollTo(0, 0);
      }),
    replace: (screen) =>
      enqueue(() => {
        stack[screenIndex()].screen = screen;
        save();
      }),
    back: () => enqueue(() => (stack.length > 1 ? traverse(() => history.back()) : undefined)),
    backToRoot: () =>
      enqueue(() => (stack.length > 1 ? traverse(() => history.go(-(stack.length - 1))) : undefined)),
    openLayer(onBack) {
      const id = ++seq;
      live.set(id, onBack);
      void enqueue(() => pushEntry({ screen: stack[stack.length - 1].screen, scroll: window.scrollY, layer: id }));
      return () => {
        if (!live.delete(id)) return; // already closed by Back
        // On top: pop it. Under a newer screen: it stays, and Back skips it when it gets there.
        void enqueue(() => (stack[stack.length - 1].layer === id ? traverse(() => history.back()) : undefined));
      };
    },
    idle: () => enqueue(() => {}),
    dispose() {
      window.removeEventListener('popstate', onPop);
      document.removeEventListener('visibilitychange', onHide);
    },
  };
}
