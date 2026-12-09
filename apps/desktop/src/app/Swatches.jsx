// The accent colour picker: one round swatch per accent, a radio group. Used by Settings (Appearance) and by the
// setup wizard's first step. Arrow keys move the choice (and wrap), Home and End jump to the ends; the selected
// swatch carries a check. Each swatch paints its own accent from tokens.css (`data-accent-scope`), so it shows the
// right shade for the theme whatever the page's accent is.
import React, { useRef } from 'react';
import { ACCENTS, ACCENT_LABELS } from '../accent.js';

function Check() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" className="swatch-check">
      <path d="M3 7.4 5.7 10 11 4.2" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function Swatches({ value, onPick, label = 'Accent colour', options = ACCENTS, size = 'md' }) {
  const list = options.filter(name => ACCENTS.includes(name));
  const refs = useRef({});
  const at = Math.max(0, list.indexOf(value));
  const move = (from, step) => {
    const next = list[(from + step + list.length) % list.length];
    refs.current[next]?.focus();
    if (next !== value) onPick(next);
  };
  const onKey = (e, i) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); move(i, 1); }
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); move(i, -1); }
    else if (e.key === 'Home') { e.preventDefault(); move(0, 0); }
    else if (e.key === 'End') { e.preventDefault(); move(list.length - 1, 0); }
  };
  return (
    <div className={`swatches swatches-${size}`} role="radiogroup" aria-label={label}>
      {list.map((name, i) => {
        const on = i === at;
        return (
          <button
            key={name}
            ref={el => { refs.current[name] = el; }}
            type="button"
            role="radio"
            aria-checked={on}
            aria-label={ACCENT_LABELS[name]}
            title={ACCENT_LABELS[name]}
            tabIndex={on ? 0 : -1}
            className={`swatch${on ? ' swatch-on' : ''}`}
            data-accent-scope={name}
            onClick={() => { if (!on) onPick(name); }}
            onKeyDown={e => onKey(e, i)}
          >
            <span className="swatch-fill" aria-hidden="true">{on ? <Check /> : null}</span>
          </button>
        );
      })}
    </div>
  );
}
