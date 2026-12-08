// Life: the light routines the agent keeps for you. Which life features are on
// (each switched by telling the agent, so it says back what changed), tonight's
// sleep hours, your wins and the ideas you have said out loud. Everything here
// is the core's (`life`); an empty list says so in plain words.
import React, { useMemo } from 'react';
import { useAppState } from '../store.js';
import { useAssistantName } from '../hooks.js';
import { Btn, Chip, Empty, Rows, Section, View } from '../ui.jsx';
import { prefill } from '../ask.js';
import { featureRows, featuresLine, ideaRows, patternRows, sleepView, switchWords, winRows } from '../lifeLogic.js';

function Feature({ row }) {
  return (
    <div className={`line life-feature${row.on ? '' : ' life-off'}`}>
      <span className="line-lead line-lead-tag"><Chip tone={row.on ? 'ok' : 'dim'}>{row.on ? 'On' : 'Off'}</Chip></span>
      <span className="line-body">
        <span className="line-text">{row.name}</span>
        {row.about && <span className="line-sub">{row.about}</span>}
        {row.on && row.values && <span className="line-sub num">{row.values}</span>}
      </span>
      <span className="line-acts">
        <Btn small kind="quiet" onClick={() => prefill(switchWords(row))} aria-label={`${row.on ? 'Turn off' : 'Turn on'} ${row.name}: puts the words in the message box`}>
          {row.on ? 'Turn off…' : 'Turn on…'}
        </Btn>
      </span>
    </div>
  );
}

function Win({ row }) {
  return (
    <div className="line">
      <span className="line-lead num">{row.day}</span>
      <span className="line-body">
        <span className="line-text">{row.what}</span>
        {(row.kind || row.source) && <span className="line-sub">{[row.kind, row.source].filter(Boolean).join(' · ')}</span>}
      </span>
    </div>
  );
}

function Idea({ row }) {
  return (
    <div className="line">
      <span className="line-lead num">{row.day}</span>
      <span className="line-body">
        <span className="line-text">{row.text}</span>
        {row.source && <span className="line-sub">{row.source}</span>}
      </span>
    </div>
  );
}

// `LifeContent` is the view without the page frame, so it can also sit in a panel on the stage.
export function LifeContent() {
  const life = useAppState(d => d.life);
  const name = useAssistantName();
  const features = useMemo(() => featureRows(life), [life]);
  const wins = useMemo(() => winRows(life?.wins), [life]);
  const todayWins = Array.isArray(life?.today?.wins) ? life.today.wins.length : 0;
  const ideas = useMemo(() => ideaRows(life?.ideas), [life]);
  const patterns = useMemo(() => patternRows(life), [life]);
  const sleep = sleepView(life?.today?.sleep);
  const sleepOn = features.some(f => f.id === 'sleep' && f.on);

  return (
    <div className="vc">
      <div className="grid-2">
        <div className="col">
          <Section title="Tonight" labelId="life-sleep">
            {sleep ? (
              <p className={`life-sleep${sleep.asleep ? ' life-sleep-now' : ''}`}>{sleep.line}</p>
            ) : (
              <Empty>{sleepOn ? 'No sleep hours are set yet.' : `Sleep hours are off, so ${name} may message you at any hour.`}</Empty>
            )}
          </Section>

          <Section title="Wins" count={wins.length || undefined} aside={todayWins ? `${todayWins} today` : undefined} labelId="life-wins">
            {wins.length === 0 ? (
              <Empty action={<Btn small onClick={() => prefill('log a win: ')}>Log a win</Btn>}>No wins logged yet. Tell {name} when something goes well and it lands here.</Empty>
            ) : (
              <Rows items={wins} estimate={44} label="Wins, newest first" keyOf={r => r.key} render={r => <Win row={r} />} />
            )}
          </Section>

          <Section title="Ideas" count={ideas.length || undefined} labelId="life-ideas">
            {ideas.length === 0 ? (
              <Empty action={<Btn small onClick={() => prefill('idea: ')}>Add an idea</Btn>}>No ideas yet. Start a sentence with “idea:” and {name} keeps it for your weekly review.</Empty>
            ) : (
              <Rows items={ideas} estimate={44} label="Ideas, newest first" keyOf={r => r.key} render={r => <Idea row={r} />} />
            )}
          </Section>
        </div>

        <div className="col">
          <Section title="Features" count={features.length || undefined} aside={featuresLine(features) || undefined} labelId="life-features">
            {features.length === 0 ? (
              <Empty>The life features were not reported. They appear here once the core can read them.</Empty>
            ) : (
              <Rows items={features} estimate={56} label="Life features" keyOf={r => r.id} render={r => <Feature row={r} />} />
            )}
            {features.length > 0 && <p className="life-fine">Switching one puts the words in the message box: send them and {name} says back what changed.</p>}
          </Section>

          {patterns.length > 0 && (
            <Section title="Patterns" count={patterns.length} labelId="life-patterns">
              <ul className="life-patterns">
                {patterns.map(p => <li key={p.key}><span>{p.text}</span><span className="life-n num" title={`Rests on ${p.n}`}>n = {p.n}</span></li>)}
              </ul>
            </Section>
          )}
        </div>
      </div>
    </div>
  );
}

function LifePage() {
  return (
    <View title="Life" sub="Light routines: sleep hours, wins, ideas">
      <LifeContent />
    </View>
  );
}

export default React.memo(LifePage);
