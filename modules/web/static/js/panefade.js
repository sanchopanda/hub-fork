// The window's dissolve between sessions where the browser's own is dear. WebKit (Safari, every browser of an iPhone, the phone
// app there) keeps the snapshots of a finished view transition: a dozen of moves between chats left hundreds of MB in the
// page's process, never given back, and iOS takes the largest page out of memory first. There the new chat fades in by an
// ordinary animation of the same length instead.
export const keepsSnapshots = /AppleWebKit\//.test(navigator.userAgent) && !/Chrom(e|ium)\//.test(navigator.userAgent);

// fn() puts the new pane in; a phone (narrow) moving between the list and a page has nothing to dissolve: main was not on the
// screen. A move that comes before the last fade is over takes its place
let last = null;
export function fadeIn(fn, narrow) {
  const app = document.getElementById("app"), screen = app.dataset.view;
  last?.cancel();
  fn();
  if (narrow && app.dataset.view !== screen) return;
  const ms = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--dur-pane")) || 140;
  last = document.querySelector("main")?.animate([{ opacity: 0.3 }, { opacity: 1 }], { duration: ms, easing: "ease-out" });
}
