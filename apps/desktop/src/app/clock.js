// The window's clock, in epoch seconds like the core's document. One place, so every view and the
// socket read "now" the same way.
export function nowSec() {
  return Math.floor(Date.now() / 1000);
}
