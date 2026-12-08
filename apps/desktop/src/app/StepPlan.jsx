// A turn's step plan, as the agent works through it (turnPlan.js).
//
// Under the running turn: the steps as a compact checklist, the one being done
// with a quiet shimmer (still, under reduced motion). On the finished turn: one
// line, "6 steps ✓", that opens to the list. Nothing here sends anything.
import React, { useId, useState } from 'react';
import { planSummary, usePlan } from './turnPlan.js';
import { ChevronIcon } from './appIcons.jsx';

const SAID = { todo: 'to do', doing: 'doing now', done: 'done', failed: 'failed' };

export function PlanSteps({ items, live = false, id }) {
  return (
    <ol className={`plan-steps${live ? ' plan-live' : ''}`} id={id} aria-label="Steps">
      {items.map((item, i) => (
        <li key={`${i}-${item.text}`} className={`plan-step plan-${item.state}`} aria-current={live && item.state === 'doing' ? 'step' : undefined}>
          <span className="plan-mark" aria-hidden="true">{item.state === 'done' ? '✓' : item.state === 'failed' ? '!' : ''}</span>
          <span className="plan-text">
            <span className="sr">{`${SAID[item.state]}: `}</span>
            {item.text}
          </span>
        </li>
      ))}
    </ol>
  );
}

/**
 * The plan of `turn` (a bare id or the strip's "turn:" one), or nothing when it
 * has none. `live`: the turn is running, so the list is open and moving; else
 * (or once the core says the turn ended) it folds to its summary.
 */
export default function TurnPlan({ turn, live = false }) {
  const plan = usePlan(turn);
  const [open, setOpen] = useState(false);
  const listId = useId();
  if (!plan || !plan.items.length) return null;
  if (live && !plan.done) {
    return (
      <div className="plan plan-running">
        <PlanSteps items={plan.items} live />
      </div>
    );
  }
  const summary = planSummary(plan.items);
  const failed = plan.items.some(i => i.state === 'failed');
  return (
    <div className={`plan plan-folded${failed ? ' plan-had-failed' : ''}`}>
      <button type="button" className="plan-fold" aria-expanded={open} aria-controls={open ? listId : undefined} onClick={() => setOpen(o => !o)}>
        <ChevronIcon open={open} />
        <span className="num">{summary}</span>
      </button>
      {open && <PlanSteps items={plan.items} id={listId} />}
    </div>
  );
}
