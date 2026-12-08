// A reply as the Chat view draws it. Where the cards and code are is decided by
// the one shared scan (src/cards.js cardSegments / streamingSegments), and a
// card is the shared <CardSlot>, so a ```card block looks and behaves the same
// on the stage and in the chat. What is left is prose, which gets the few
// markdown blocks models actually write: headings, lists, tables, quotes,
// rules, and inline code, bold, italic and links.
import React from 'react';
import { cardSegments, mayHaveCards, safeUrl, streamingSegments } from '../cards.js';
import { CardSkeleton, CardSlot } from '../Card.jsx';
import { openExternal } from '../uiContext.js';

// `code`, **bold**, [text](https://…), *italic*, _italic_
const INLINE = /(`[^`\n]+`|\*\*[^*\n]+?\*\*|\[[^\]\n]+\]\(https?:\/\/[^)\s]+\)|(?<![\w*])\*[^*\s][^*\n]*?\*(?![\w*])|(?<![\w_])_[^_\s][^_\n]*?_(?![\w_]))/;
const SPLIT = new RegExp(INLINE.source, 'g');
const LINK = /^\[([^\]]+)\]\(([^)\s]+)\)$/;

export function inline(text) {
  const parts = String(text ?? '').split(SPLIT);
  return parts.map((p, i) => {
    if (!p) return null;
    // A split with one capturing group puts the matches at the odd places.
    if (i % 2 === 0) return <React.Fragment key={i}>{p}</React.Fragment>;
    if (p.startsWith('`')) return <code key={i} className="chat-code">{p.slice(1, -1)}</code>;
    if (p.startsWith('**')) return <strong key={i}>{inline(p.slice(2, -2))}</strong>;
    const link = LINK.exec(p);
    if (link) {
      const url = safeUrl(link[2]);
      if (!url) return <React.Fragment key={i}>{link[1]}</React.Fragment>;
      return (
        <a key={i} className="chat-link" href={url} title={url} onClick={e => { e.preventDefault(); openExternal(url); }}>
          {inline(link[1])}
        </a>
      );
    }
    return <em key={i}>{inline(p.slice(1, -1))}</em>;
  });
}

const BULLET = /^(\s*)([-*•]|\d{1,3}[.)])\s+(.*)$/;
const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s*([-*_])(?:\s*\1){2,}\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
const QUOTE = /^\s*>\s?(.*)$/;

function cells(line) {
  let s = line.trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|')) s = s.slice(0, -1);
  return s.split('|').map(c => c.trim());
}

// A table starts at a line with pipes whose next line is a delimiter row with as many cells.
function tableAt(lines, i) {
  const line = lines[i];
  const next = lines[i + 1];
  return line.includes('|') && next !== undefined && TABLE_RULE.test(next) && cells(line).length >= 2
    && cells(next).length === cells(line).length;
}

function startsBlock(lines, i) {
  const line = lines[i];
  return HEADING.test(line) || RULE.test(line) || BULLET.test(line) || QUOTE.test(line) || tableAt(lines, i);
}

/** Prose as blocks: [{k: h|p|ul|ol|table|quote|hr, …}]. Exported for the tests. */
export function blocks(text) {
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    const h = HEADING.exec(line);
    if (h) { out.push({ k: 'h', level: h[1].length, text: h[2] }); i += 1; continue; }
    if (RULE.test(line)) { out.push({ k: 'hr' }); i += 1; continue; }
    if (tableAt(lines, i)) {
      const head = cells(line);
      const align = cells(lines[i + 1]).map(c => (c.endsWith(':') ? (c.startsWith(':') ? 'center' : 'right') : 'left'));
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) { rows.push(cells(lines[i])); i += 1; }
      out.push({ k: 'table', head, align, rows });
      continue;
    }
    const b = BULLET.exec(line);
    if (b) {
      const ordered = /\d/.test(b[2]);
      const items = [];
      const start = ordered ? parseInt(b[2], 10) || 1 : 1;
      while (i < lines.length) {
        const m = BULLET.exec(lines[i]);
        if (!m || /\d/.test(m[2]) !== ordered) break;
        items.push({ text: m[3], depth: m[1].length >= 2 ? 1 : 0 });
        i += 1;
        // A wrapped item: the indented lines under it are its own.
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !BULLET.test(lines[i])) {
          items[items.length - 1].text += `\n${lines[i].trim()}`;
          i += 1;
        }
      }
      out.push({ k: ordered ? 'ol' : 'ul', start, items });
      continue;
    }
    const q = QUOTE.exec(line);
    if (q) {
      const said = [];
      while (i < lines.length && QUOTE.test(lines[i])) { said.push(QUOTE.exec(lines[i])[1]); i += 1; }
      out.push({ k: 'quote', text: said.join('\n') });
      continue;
    }
    const para = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !startsBlock(lines, i)) { para.push(lines[i]); i += 1; }
    out.push({ k: 'p', text: para.join('\n') });
  }
  return out;
}

function Block({ b }) {
  switch (b.k) {
    case 'h': {
      const Tag = b.level <= 2 ? 'h3' : 'h4';
      return <Tag className="chat-h">{inline(b.text)}</Tag>;
    }
    case 'hr':
      return <hr className="chat-hr" />;
    case 'ul':
      return <ul className="chat-ul">{b.items.map((it, i) => <li key={i} data-depth={it.depth || undefined}>{inline(it.text)}</li>)}</ul>;
    case 'ol':
      return <ol className="chat-ol" start={b.start !== 1 ? b.start : undefined}>{b.items.map((it, i) => <li key={i} data-depth={it.depth || undefined}>{inline(it.text)}</li>)}</ol>;
    case 'quote':
      return <blockquote className="chat-quote">{inline(b.text)}</blockquote>;
    case 'table':
      return (
        <div className="chat-table-wrap">
          <table className="chat-table">
            <thead><tr>{b.head.map((c, i) => <th key={i} style={b.align[i] !== 'left' ? { textAlign: b.align[i] } : undefined}>{inline(c)}</th>)}</tr></thead>
            <tbody>
              {b.rows.map((row, r) => (
                <tr key={r}>{b.head.map((_, i) => <td key={i} style={b.align[i] !== 'left' ? { textAlign: b.align[i] } : undefined}>{inline(row[i] ?? '')}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    default:
      return <p className="chat-p">{inline(b.text)}</p>;
  }
}

function prose(text, key) {
  return blocks(text).map((b, i) => <Block key={`${key}-${i}`} b={b} />);
}

function code(part, key) {
  const lang = (/^```([\w+-]*)/.exec(part) || [])[1] || '';
  const body = part.replace(/^```[^\n]*\n?/, '').replace(/```$/, '').replace(/\n$/, '');
  return (
    <pre key={key} className="chat-pre" data-lang={lang || undefined}><code>{body}</code></pre>
  );
}

/** A reply's body. `streaming`: a card still being written is a skeleton, not half a JSON object. */
export function replyBody(text, streaming = false) {
  const source = String(text ?? '');
  if (!mayHaveCards(source)) return prose(source, 't');
  const segs = streaming ? streamingSegments(source) : cardSegments(source);
  const out = [];
  segs.forEach((seg, i) => {
    if (seg.kind === 'card') out.push(<CardSlot key={`c${i}`} spec={seg.spec} />);
    else if (seg.kind === 'pending') { if (seg.state === 'card') out.push(<CardSkeleton key={`s${i}`} />); }
    else if (seg.kind === 'code') out.push(code(seg.text, `k${i}`));
    else out.push(...prose(seg.text, `t${i}`));
  });
  return out;
}
