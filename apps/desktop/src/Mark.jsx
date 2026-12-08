// The app's mark: a rounded square holding a small teal-to-violet orb, no text. Drawn inline so it
// follows the theme's tokens (--orb-from, --orb-to, --bg-raised) and stays sharp at any size.
// Decorative: the control that holds it carries the label.
import React, { useId } from 'react';

export default function Mark({ size = 24, className = '' }) {
  const id = useId().replace(/:/g, '');
  const orb = `pa-mark-orb-${id}`;
  const glow = `pa-mark-glow-${id}`;
  return (
    <svg
      className={`pa-mark ${className}`}
      width={size}
      height={size}
      viewBox="0 0 32 32"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <radialGradient id={orb} cx="38%" cy="34%" r="70%">
          <stop offset="0%" style={{ stopColor: 'var(--orb-from)' }} />
          <stop offset="100%" style={{ stopColor: 'var(--orb-to)' }} />
        </radialGradient>
        <radialGradient id={glow} cx="50%" cy="50%" r="50%">
          <stop offset="55%" style={{ stopColor: 'var(--orb-from)', stopOpacity: 0.22 }} />
          <stop offset="100%" style={{ stopColor: 'var(--orb-to)', stopOpacity: 0 }} />
        </radialGradient>
      </defs>
      <rect x="1" y="1" width="30" height="30" rx="8" style={{ fill: 'var(--bg-raised)', stroke: 'var(--hairline-strong)' }} strokeWidth="1" />
      <circle cx="16" cy="16" r="11" fill={`url(#${glow})`} />
      <circle cx="16" cy="16" r="7.5" fill={`url(#${orb})`} />
    </svg>
  );
}
