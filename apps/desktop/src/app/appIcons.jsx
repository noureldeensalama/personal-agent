// Icons the app window needs that src/icons.jsx does not have yet, drawn the
// same way: 24-unit grid, stroke only, currentColor, hidden from screen readers
// because the control that holds one carries the label.
import React from 'react';

const base = (size, extra = {}) => ({
  width: size,
  height: size,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.8,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': 'true',
  focusable: 'false',
  ...extra,
});

export const TodayIcon = ({ size = 20 }) => (
  <svg {...base(size)}>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8" />
  </svg>
);

export const MemoryIcon = ({ size = 20 }) => (
  <svg {...base(size)}>
    <path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z" />
    <path d="M5 17a3 3 0 0 1 3-3h11M9 8h6" />
  </svg>
);

export const SettingsIcon = ({ size = 20 }) => (
  <svg {...base(size)}>
    <path d="M4 7h9M17 7h3M4 17h3M11 17h9" />
    <circle cx="15" cy="7" r="2" />
    <circle cx="9" cy="17" r="2" />
  </svg>
);

// Something that comes round again by itself.
export const StopIcon =({ size = 12 }) => (
  <svg {...base(size, { strokeWidth: 2 })}>
    <rect x="6" y="6" width="12" height="12" rx="2" />
  </svg>
);

export const SidebarIcon = ({ size = 16 }) => (
  <svg {...base(size)}>
    <rect x="3" y="4" width="18" height="16" rx="2.5" />
    <path d="M15 4v16" />
  </svg>
);

export const ArrowIcon = ({ size = 14 }) => (
  <svg {...base(size, { strokeWidth: 2 })}>
    <path d="M5 12h14M13 6l6 6-6 6" />
  </svg>
);

export const CommandIcon = ({ size = 14 }) => (
  <svg {...base(size)}>
    <path d="M9 9h6v6H9zM9 9V6.5A2.5 2.5 0 1 0 6.5 9H9zM15 9V6.5A2.5 2.5 0 1 1 17.5 9H15zM9 15v2.5A2.5 2.5 0 1 1 6.5 15H9zM15 15v2.5a2.5 2.5 0 1 0 2.5-2.5H15z" />
  </svg>
);

export const ChevronIcon = ({ size = 12, open = false }) => (
  <svg {...base(size, { strokeWidth: 2 })} style={{ transform: open ? 'rotate(90deg)' : undefined }}>
    <path d="M9 6l6 6-6 6" />
  </svg>
);

// Days side by side: the life log.
export const LifeIcon = ({ size = 20 }) => (
  <svg {...base(size)}>
    <path d="M5 20V11M10 20V5M15 20v-6M20 20V8" />
  </svg>
);

// The conversation: one speech bubble, two lines of words in it.
export const ChatIcon = ({ size = 20 }) => (
  <svg {...base(size)}>
    <path d="M6.5 4h11a2.5 2.5 0 0 1 2.5 2.5v7a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4v-4A2.5 2.5 0 0 1 4 13.5v-7A2.5 2.5 0 0 1 6.5 4z" />
    <path d="M8.5 8.5h7M8.5 11.5h4.5" />
  </svg>
);

// Two sheets, the front one whole: copy.
export const CopyIcon = ({ size = 14 }) => (
  <svg {...base(size)}>
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path d="M15 9V6.5A2.5 2.5 0 0 0 12.5 4h-6A2.5 2.5 0 0 0 4 6.5v6A2.5 2.5 0 0 0 6.5 15H9" />
  </svg>
);

// A capsule on a stand: the microphone, for the voice capsule (VoiceCapsule.jsx).
export const MicIcon = ({ size = 14 }) => (
  <svg {...base(size)}>
    <rect x="9" y="3" width="6" height="11" rx="3" />
    <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" />
  </svg>
);

export const CheckIcon = ({ size = 14 }) => (
  <svg {...base(size, { strokeWidth: 2 })}>
    <path d="M5 12.5l4.5 4.5L19 7.5" />
  </svg>
);

// An approval: the gate between what the agent wants to do and it happening.
export const ShieldIcon = ({ size = 14 }) => (
  <svg {...base(size)}>
    <path d="M12 3l7 3v5.5c0 4.3-2.9 8.1-7 9.5-4.1-1.4-7-5.2-7-9.5V6z" />
    <path d="M9 12l2 2 4-4" />
  </svg>
);

// A question the agent is waiting on.
export const AskIcon = ({ size = 14 }) => (
  <svg {...base(size)}>
    <circle cx="12" cy="12" r="9" />
    <path d="M9.6 9.3a2.5 2.5 0 0 1 4.8 1c0 1.7-2.4 2.2-2.4 3.7M12 17.2v.01" />
  </svg>
);
