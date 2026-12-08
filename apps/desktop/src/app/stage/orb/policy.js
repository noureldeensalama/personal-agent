// How often the orb draws. It has to stay cheap on an 8 GB laptop that swaps,
// so the rule is: draw only what can be seen, only as often as the motion needs.
//
//   hidden, occluded, minimised, or another view is up   stopped (no rAF at all)
//   prefers-reduced-motion                               static: one frame per change,
//                                                        and the frames of a cross-fade
//   listening, thinking, working, speaking               60 fps
//   a scene transition or a state blend                  60 fps
//   a moment playing (recalled memories drifting in)     60 fps, only while it plays
//   idle, needs-you, error                               30 fps
//   asleep                                               12 fps
//   window visible but not focused                       at most 30 fps

export const ACTIVE_STATES = Object.freeze(['listening', 'thinking', 'working', 'speaking']);

export function framePolicy({ visible = true, shown = true, focused = true, reducedMotion = false, state = 'idle', blending = false, moving = false, moment = false } = {}) {
  if (!visible || !shown) return { mode: 'stopped', fps: 0 };
  if (reducedMotion) return { mode: 'static', fps: 0 };
  let fps = 30;
  if (ACTIVE_STATES.includes(state) || blending || moving || moment) fps = 60;
  else if (state === 'asleep') fps = 12;
  if (!focused) fps = Math.min(fps, 30);
  return { mode: 'live', fps };
}

// The loop itself, with rAF passed in so the policy can be tested against a
// fake display. `draw(now, dt)` is called at the policy's rate; in static mode
// it is called once per `invalidate()` and for as long as `wantsFrame(now)`
// says a cross-fade is still running.
export function createLoop({ draw, raf, caf, wantsFrame = () => false }) {
  let policy = { mode: 'stopped', fps: 0 };
  let handle = 0;
  let last = 0;
  let due = 0;
  let dirty = true;
  let landing = false;

  function tick(now) {
    handle = 0;
    if (policy.mode === 'stopped') return;
    if (policy.mode === 'static') {
      const want = wantsFrame(now);
      // The frame after a cross-fade ends is drawn too, so the fade lands exactly on its colour.
      if (dirty || want || landing) {
        dirty = false;
        draw(now, 0);
      }
      landing = want;
      if (want) handle = raf(tick);
      return;
    }
    const every = 1000 / policy.fps;
    // A display tick lands a hair early or late: 4 ms of slack keeps 60 at 60.
    if (now - due >= -4) {
      const dt = last ? Math.min(100, now - last) : every;
      last = now;
      due = now - due > every ? now + every : due + every;
      draw(now, dt);
    }
    handle = raf(tick);
  }

  function arm() {
    if (handle || policy.mode === 'stopped') return;
    if (policy.mode === 'static' && !dirty) return;
    handle = raf(tick);
  }

  return {
    get policy() { return policy; },
    get running() { return handle !== 0; },
    setPolicy(next) {
      const changed = next.mode !== policy.mode || next.fps !== policy.fps;
      policy = next;
      if (!changed) return;
      if (policy.mode === 'stopped') {
        if (handle) caf(handle);
        handle = 0;
        last = 0;
        return;
      }
      last = 0;
      due = 0;
      dirty = true;
      arm();
    },
    /** Something changed that a still frame must show (a state, a theme, a size). */
    invalidate() {
      dirty = true;
      arm();
    },
    stop() {
      if (handle) caf(handle);
      handle = 0;
      policy = { mode: 'stopped', fps: 0 };
    },
  };
}
