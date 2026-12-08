// Where everything on the stage goes, for a stage of w x h CSS px.
//
// The orb is the anchor. Its circle (with room for ripples, ORB_REACH) is
// reserved first, in every scene and at every size, and nothing is placed over
// it. Under it the orb carries one band for the transcript (when the stage is
// calm, the goal sits there instead) and, under that, the small status word.
// Everything else goes AROUND that column: glanceables on a ring, a need or a
// headline beside it, panels on one side or both, or below it in a tall narrow
// window. When content needs room the orb slides, never off the stage and never
// below ORB_MIN of its calm size.
//
// Nothing here measures the DOM: the stage is laid out from its size and scene
// alone, so a transition is one change of transforms, and the tests can check
// every size without a browser. Orb states never change the layout.

export const ORB_SHARE = 0.46; // of the stage's shorter side, when calm
export const ORB_SHOW = 0.76; //  of that, beside panels
export const ORB_ASIDE = 0.86; // of that, beside a need or a headline
export const ORB_MIN = 0.7; //   never smaller than this beside anything
// Ripples and the cursor push dots out past the resting radius; streams orbit
// further out still but are thin, and may pass over empty margin only.
export const ORB_REACH = 1.2;
const PAD = 24;
const TOP = 56;
const COMPOSER_H = 44;
const GAP = 28; //  from the orb's reach to content beside it
const CGAP = 16; // between two panels on the same side
export const PANEL_MIN = 420;
export const PANEL_IDEAL = 540;
export const PANEL_WIDE = 680;
export const PANEL_MAX = 760;
// The transcript: four 21 px lines at most, directly under the orb.
export const BAND_H = 84;
export const BAND_MAX_W = 520;
const BAND_GAP = 6;
export const STATUS_H = 18;
const STATUS_GAP = 4;
// What the orb carries under its reach: the band and the status word.
export const UNDER = BAND_GAP + BAND_H + STATUS_GAP + STATUS_H;
const ASIDE_W = { need: 440, text: 460 };
const ASIDE_H = 360;
const BELOW_MIN_H = 360;
// The health pill (Stage.jsx HealthPill): the room it may take, and its right edge from the stage's right.
export const PILL_ROOM = 184;
const PILL_RIGHT = 76;
// The work chips under the caption (Caption.jsx WorkChips) take the status word's place, a little taller.
export const CHIPS_H = 26;

/** How many panel columns of PANEL_MIN fit in a width (1 to 3). */
export function panelColumns(contentWidth) {
  return Math.max(1, Math.min(3, Math.floor((contentWidth + CGAP) / (PANEL_MIN + CGAP))));
}

// Glanceables sit on one invisible ring round the orb, each at its own place:
// the time top-left, what needs you lower-left, the next event right, the next
// move lower-right; today's three sit in the band under the orb. Angles are degrees
// clockwise from three o'clock; the four side slots mirror each other, so the
// composition is balanced whichever of them are empty.
export const RING_TILT = 23;
const RING = [
  { id: 'clock', deg: 180 + RING_TILT },
  { id: 'needs', deg: 180 - RING_TILT },
  { id: 'event', deg: 360 - RING_TILT },
  { id: 'next', deg: RING_TILT },
];
export const GLANCE_MAX_W = 300;
// A side glanceable is at most this tall (a label, two lines, a small line); today's three is one compact block.
export const GLANCE_H = 92;
export const THREE_H = 64;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** The orb's reach for a share of its calm diameter. */
const reachOf = (d0, share) => (share * d0 * ORB_REACH) / 2;

/** The orb and what it carries under it, centred in [top, bottom]: the orb's centre y. */
function centreY(R, top, bottom) {
  const group = 2 * R + UNDER;
  return top + Math.max(0, (bottom - top - group) / 2) + R;
}

/** The band and the status word under an orb at (cx, cy, R), as wide as `room` allows. */
function under(out, cx, cy, R, room) {
  const bw = Math.max(120, Math.min(BAND_MAX_W, room));
  const y = cy + R + BAND_GAP;
  out.band = { x: cx - bw / 2, y, w: bw, h: BAND_H };
  out.status = { x: cx - bw / 2, y: y + BAND_H + STATUS_GAP, w: bw, h: STATUS_H };
}

/**
 * The layout for a stage of `w` x `h` in `scene`:
 *   panels  how many panels are open (show)
 *   wide    the front panel wants room (a whole view): it gets a wider column, or the room below
 *   aside   'need' | 'text': a need or a headline sits beside the orb (needs-you, conversation)
 */
export function solve({ w, h, scene = 'calm', panels = 0, wide = false, aside = '' }) {
  const m = Math.min(w, h);
  const d0 = ORB_SHARE * m;
  const composerTop = h - PAD - COMPOSER_H;
  const bottom = composerTop - 8;
  // The tallest the orb may be and still carry its band and status above the composer.
  const fitV = (bottom - TOP - UNDER) / 2;
  const fitH = w / 2 - PAD;
  const out = {
    w, h, scene,
    orb: null,
    glance: [],
    band: null,
    status: null,
    aside: null,
    columns: [],
    below: false,
    // The panels' chips, top left; they stop short of the health pill and the window's tools, top right.
    chips: { x: PAD, y: 12, w: Math.max(120, w - 2 * PAD - 96 - PILL_ROOM), h: 32 },
    // The line's health: its right edge just left of the window's tools (app.css .main-tools).
    pill: { x: w - PILL_RIGHT, y: 20, w: PILL_ROOM - 12, h: 28 },
    composer: null,
  };
  const composerW = Math.min(560, w - 2 * 48);
  out.composer = { x: (w - composerW) / 2, y: composerTop, w: composerW, h: COMPOSER_H };
  const orb = (cx, cy, R) => {
    const r = R / ORB_REACH;
    out.orb = { cx, cy, r, d: 2 * r, d0, scale: (2 * r) / d0 };
  };

  if (scene === 'show' && panels > 0) {
    let R = Math.min(reachOf(d0, ORB_SHOW), fitV, fitH);
    const Rmin = Math.min(R, reachOf(d0, ORB_MIN));
    // Both sides: as many PANEL_MIN columns as fit beside an orb column in the middle.
    const both = w - 2 * PAD - 2 * R - 2 * GAP;
    const n = Math.min(panels, 3, panelColumns(both));
    if (n >= 2) {
      const nl = Math.floor(n / 2);
      const nr = n - nl;
      const pw = Math.min(PANEL_MAX, (both - (n - 2) * CGAP) / n);
      const leftW = nl * pw + (nl - 1) * CGAP;
      const rightW = nr * pw + (nr - 1) * CGAP;
      const x0 = PAD + leftW + GAP;
      const x1 = w - PAD - rightW - GAP;
      const cx = (x0 + x1) / 2;
      const cy = centreY(R, TOP, bottom);
      orb(cx, cy, R);
      const colH = h - TOP - PAD;
      // The front panel sits right of the orb, the next left of it, a third outside the first.
      const rightX = w - PAD - rightW;
      const leftX = PAD + leftW - pw;
      out.columns.push({ x: rightX, y: TOP, w: pw, h: colH });
      out.columns.push({ x: leftX, y: TOP, w: pw, h: colH });
      if (nr > 1) out.columns.push({ x: rightX + pw + CGAP, y: TOP, w: pw, h: colH });
      under(out, cx, cy, R, Math.min(x1 - x0 + 2 * GAP - 24, 2 * (cx - x0 + GAP - 12)));
      const cw = Math.min(560, x1 - x0 + 2 * GAP - 24);
      out.composer = { x: cx - cw / 2, y: composerTop, w: cw, h: COMPOSER_H };
      return out;
    }
    // One column beside the orb. Without the room it wants, a whole view may take the room below.
    const want = wide ? PANEL_WIDE : PANEL_IDEAL;
    const sideMax = R2 => w - 2 * PAD - 2 * R2 - GAP;
    if (sideMax(R) < PANEL_MIN) R = Math.max(Rmin, (w - 2 * PAD - GAP - PANEL_MIN) / 2);
    const side = sideMax(R);
    const belowR = Math.min(reachOf(d0, ORB_SHOW), fitH);
    const belowTop = TOP + 2 * belowR + UNDER + GAP;
    const belowRoom = bottom - belowTop;
    if ((side < PANEL_MIN || (wide && side < 0.85 * want)) && belowRoom >= BELOW_MIN_H) {
      // A tall narrow window: the orb on top, centred; the panel under what it carries.
      const cx = w / 2;
      const cy = TOP + belowR;
      orb(cx, cy, belowR);
      out.below = true;
      under(out, cx, cy, belowR, w - 2 * PAD);
      out.columns.push({ x: PAD, y: belowTop, w: w - 2 * PAD, h: belowRoom });
      return out;
    }
    // The panel takes the room right of a centred orb when that is enough; otherwise it takes
    // what it wants and the orb is centred in what is left.
    const rightOfCentre = w - PAD - (w / 2 + R + GAP);
    const pw = clamp(Math.max(want, Math.min(rightOfCentre, PANEL_MAX)), Math.min(PANEL_MIN, side), side);
    const px = w - PAD - pw;
    const cx = w / 2 + R + GAP <= px + 0.5 ? w / 2 : Math.max(PAD + R, (PAD + px - GAP) / 2);
    const cy = centreY(R, TOP, bottom);
    orb(cx, cy, R);
    out.columns.push({ x: px, y: TOP, w: pw, h: h - TOP - PAD });
    under(out, cx, cy, R, Math.min(2 * (cx - PAD), 2 * (px - 12 - cx)));
    const cw = Math.min(560, 2 * Math.min(cx - PAD, px - 12 - cx));
    out.composer = { x: cx - cw / 2, y: composerTop, w: cw, h: COMPOSER_H };
    return out;
  }

  if (aside === 'need' || aside === 'text') {
    // The orb and the thing beside it, centred together.
    let R = Math.min(reachOf(d0, ORB_ASIDE), fitV, fitH);
    let aw = ASIDE_W[aside];
    const fit = () => 2 * R + GAP + aw <= w - 2 * PAD;
    if (!fit()) R = Math.max(Math.min(R, reachOf(d0, ORB_MIN)), (w - 2 * PAD - GAP - aw) / 2);
    if (!fit()) aw = Math.max(280, w - 2 * PAD - GAP - 2 * R);
    const start = (w - (2 * R + GAP + aw)) / 2;
    const cx = start + R;
    const ax = start + 2 * R + GAP;
    const cy = centreY(R, TOP, bottom);
    orb(cx, cy, R);
    const ah = Math.min(ASIDE_H, h - TOP - PAD - COMPOSER_H - 16);
    const ay = clamp(cy - ah / 2, TOP, composerTop - 8 - ah);
    out.aside = { x: ax, y: ay, w: aw, h: ah, kind: aside };
    under(out, cx, cy, R, Math.min(2 * (cx - PAD), 2 * (ax - 12 - cx)));
    if (ay + ah > composerTop - 4) {
      const cw = Math.min(560, 2 * Math.min(cx - PAD, ax - 12 - cx));
      out.composer = { x: cx - cw / 2, y: composerTop, w: cw, h: COMPOSER_H };
    }
    return out;
  }

  // Calm and conversation: the orb in the middle, the same place in both, so talking moves nothing.
  const R = Math.min(reachOf(d0, 1), fitV, fitH);
  const cx = w / 2;
  const cy = centreY(R, TOP, bottom);
  orb(cx, cy, R);
  under(out, cx, cy, R, w - 2 * PAD);

  if (scene === 'calm') {
    const r = out.orb.r;
    // One ring: the orb's reach plus the same gap everywhere.
    const gap = Math.max(26, Math.min(64, w * 0.04));
    // Far enough out that a side block's inner corner clears the orb's reach (a narrow stage needs more).
    const cos = Math.cos((RING_TILT * Math.PI) / 180);
    const sin = Math.sin((RING_TILT * Math.PI) / 180);
    let ring = r * 1.06 + gap;
    while (Math.hypot(cos * ring, Math.max(0, sin * ring - GLANCE_H / 2)) < R + 6) ring += 2;
    out.ring = ring;
    for (const slot of RING) {
      const a = (slot.deg * Math.PI) / 180;
      const x = cx + Math.cos(a) * ring;
      const y = cy + Math.sin(a) * ring;
      const left = Math.cos(a) < 0;
      const room = left ? x - PAD : w - PAD - x;
      out.glance.push({ id: slot.id, x, y, side: left ? 'left' : 'right', w: Math.max(120, Math.min(GLANCE_MAX_W, room)), h: GLANCE_H });
    }
    // Today's three: in the band under the orb, which is empty while nobody is talking.
    const gw = Math.min(360, out.band.w);
    out.glance.push({ id: 'three', x: cx, y: out.band.y + THREE_H / 2, side: 'center', w: gw, h: THREE_H });
  }
  return out;
}

/**
 * Where the status word goes: under the band, or, while the stage is calm and nothing holds the band (today's
 * three is off, nobody is talking), at the band's top, close under the orb, so the one line that says what needs you
 * reads as the orb's own and does not float far below it. It slides down when the talk takes the band.
 */
export function statusAt(layout, bandFree = false) {
  if (!bandFree || !layout.band || !layout.status || layout.scene !== 'calm') return layout.status;
  return { ...layout.status, y: layout.band.y + BAND_GAP };
}

/** True when the circle (cx, cy, r) and the rectangle share any point. */
export function circleHitsRect(cx, cy, r, rect) {
  const nx = Math.max(rect.x, Math.min(cx, rect.x + rect.w));
  const ny = Math.max(rect.y, Math.min(cy, rect.y + rect.h));
  const dx = cx - nx;
  const dy = cy - ny;
  return dx * dx + dy * dy < r * r;
}

/** The rectangle a glanceable's text may fill, from its anchor. */
export function glanceRect(slot, height = slot.h || 64) {
  const x = slot.side === 'left' ? slot.x - slot.w : slot.side === 'center' ? slot.x - slot.w / 2 : slot.x;
  return { x, y: slot.y - height / 2, w: slot.w, h: height };
}

/** True when two rectangles share any area. */
export function rectsHit(a, b) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/** Every text block and panel of a solved layout, for the overlap checks. In calm today's three holds the band. */
export function blocks(layout) {
  const list = [];
  for (const slot of layout.glance) list.push({ name: `glance:${slot.id}`, ...glanceRect(slot) });
  if (layout.band && layout.scene !== 'calm') list.push({ name: 'band', ...layout.band });
  for (const key of ['status', 'aside', 'composer', 'chips']) if (layout[key]) list.push({ name: key, ...layout[key] });
  layout.columns.forEach((c, i) => list.push({ name: `column:${i}`, ...c }));
  return list;
}
