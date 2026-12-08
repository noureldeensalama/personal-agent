// The icon set.
//
// Stroke-based, 24-unit grid, `currentColor` throughout — so an icon takes
// the colour of whatever it sits in and never needs its own palette. All
// default to `aria-hidden` because every use of an icon here is either
// decorative next to a label or already carries its own aria-label on the
// button that wraps it; announcing the glyph as well would make a screen
// reader say "image, Copy" for every control.

import React from 'react';

const base = (size, extra = {}) => ({
  width: size,
  height: size,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': 'true',
  focusable: 'false',
  ...extra,
});

export const MicIcon = ({ size = 17 }) => (
  <svg {...base(size)}>
    <rect x="9" y="2" width="6" height="12" rx="3" />
    <path d="M5 10a7 7 0 0 0 14 0" />
    <line x1="12" y1="17" x2="12" y2="22" />
  </svg>
);

export const CopyIcon = ({ size = 12 }) => (
  <svg {...base(size)}>
    <rect x="9" y="9" width="13" height="13" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </svg>
);

// A filled square: the stop glyph every player uses. Not a bin: stopping deletes nothing.
export const StopIcon = ({ size = 13 }) => (
  <svg {...base(size)}>
    <rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" />
  </svg>
);

export const CheckIcon = ({ size = 13 }) => (
  <svg {...base(size, { strokeWidth: 2.4 })}>
    <polyline points="20 6 9 17 4 12" />
  </svg>
);

export const ChevronIcon = ({ size = 11 }) => (
  <svg {...base(size, { strokeWidth: 2.4 })}>
    <polyline points="6 9 12 15 18 9" />
  </svg>
);

export const SpeakerIcon = ({ size = 14, off = false }) => (
  <svg {...base(size)}>
    <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
    {off ? <line x1="23" y1="9" x2="17" y2="15" /> : <path d="M15.5 8.5a5 5 0 0 1 0 7" />}
    {off && <line x1="17" y1="9" x2="23" y2="15" />}
  </svg>
);

export const SearchIcon = ({ size = 15 }) => (
  <svg {...base(size)}>
    <circle cx="11" cy="11" r="7" />
    <path d="m20 20-3.6-3.6" />
  </svg>
);
