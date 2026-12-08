"""pa_research: look it up before answering, for free, and remember what was found.

Without a search backend a model answers questions about the world from its own memory, which goes stale. This
searches with the keyless ddgs metasearch library (DuckDuckGo, Bing, Brave and others: no key, no cost), opens the
best pages, keeps the passages that answer the query, and returns them with each source's title, address and date in
one call. Every lookup is kept in <app_support>/knowledge/research.jsonl; `earlier_findings` hands the matching ones
back on a later turn, dated, so the agent builds on what it already learned and knows when to look again.
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import re
import time
from urllib.parse import urlsplit

from .recall import _STOP
from .os_layer import app_support

SCHEMA = {
    "name": "pa_research",
    "description": (
        "Look something up on the web before you answer (free). It searches, opens the best pages and returns the "
        "passages that answer the query, each with its source, address and date, plus the other results. Use it for "
        "any question about the world: facts that change (prices, limits, versions, news, people, companies, "
        "competitors, laws), how-tos, comparisons, 'is it true that'. One focused query per call; for a hard or "
        "disputed question call it again from another angle (2-3 calls) before you answer. fresh=true for news or "
        "anything from the last weeks. urls = pages to read directly. Logged-in or script-heavy sites (X, LinkedIn, "
        "Instagram): use the browser tools instead."),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look up, as a search query."},
            "fresh": {"type": "boolean", "description": "Recent results only: the news and this month for news, this "
                                                         "year's pages for how-tos."},
            "deep": {"type": "boolean", "description": "Read more pages (slower). For research jobs, not quick questions."},
            "urls": {"type": "array", "items": {"type": "string"}, "description": "Pages to read instead of searching."},
        },
        "required": [],
    },
}

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0 Safari/537.36")
SKIP_HOSTS = ("x.com", "twitter.com", "linkedin.com", "facebook.com", "instagram.com", "tiktok.com",
              "pinterest.com", "quora.com")
FETCH_S = 8
BUDGET_S = 12
MAX_BYTES = 2_500_000


def _app_support() -> str:
    return app_support()


def store_path() -> str:
    return os.path.join(_app_support(), "knowledge", "research.jsonl")


def check_available() -> bool:
    try:
        import ddgs  # noqa: F401
        return True
    except ImportError:
        return False


def _words(text) -> set:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.+-]*", str(text or "").lower()) if w not in _STOP and len(w) > 1}


def _host(url) -> str:
    host = (urlsplit(str(url)).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def passages(text: str, query: str, budget: int) -> str:
    """The paragraphs that share the most words with the query, in page order, within `budget` characters."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z0-9#*•-])", str(text or "")) if len(p.strip()) > 40]
    if not paras:
        return str(text or "")[:budget]
    want = _words(query)
    scored = sorted(range(len(paras)), key=lambda i: (-len(want & _words(paras[i])), i))
    keep, used = [], 0
    for i in scored:
        if used >= budget:
            break
        piece = paras[i][: max(0, budget - used)]
        keep.append((i, piece))
        used += len(piece) + 1
    return "\n".join(p for _, p in sorted(keep))


HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "en;q=0.9,*;q=0.5"}
# A page whose own HTML holds no readable text (built by scripts) or that walls off scripts (403, 429, 503) is read
# through the free, keyless Jina reader, which renders it first (PA_RESEARCH_READER=0 turns it off: the reader then
# never sees the addresses being read).
READER = "https://r.jina.ai/"
READER_S = 7
MIN_TEXT = 200


def _plain_text(html: str) -> str:
    """What a page says when trafilatura finds no article in it: its descriptions and its headings, paragraphs and
    list items, tags stripped."""
    import html as htmlmod
    bits = re.findall(r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]*content=["\']([^"\']+)',
                      html, re.I)
    bits += re.findall(r'"(?:articleBody|description)"\s*:\s*"((?:[^"\\]|\\.){80,})"', html)
    body = re.sub(r"<(script|style|noscript|svg|nav|footer|header)\b.*?</\1>", " ", html, flags=re.I | re.S)
    for block in re.findall(r"<(h[1-3]|p|li|blockquote)\b[^>]*>(.*?)</\1>", body, re.I | re.S):
        text = " ".join(re.sub(r"<[^>]+>", " ", block[1]).split())
        if len(text) > 25:
            bits.append(text)
    seen, out = set(), []
    for bit in bits:
        bit = " ".join(htmlmod.unescape(bit.replace("\\n", " ").replace('\\"', '"')).split())
        if bit and bit not in seen:
            seen.add(bit)
            out.append(bit)
    return "\n\n".join(out)


def _via_reader(url: str, started: float, why: str) -> dict:
    if os.environ.get("PA_RESEARCH_READER", "1") == "0":
        return {"url": url, "error": why}
    import httpx
    try:
        with httpx.Client(follow_redirects=True, timeout=READER_S, headers={"Accept": "text/plain"}) as client:
            response = client.get(READER + url)
        raw = response.text if response.status_code < 400 else ""
    except Exception:
        raw = ""
    head, _sep, body = raw.partition("Markdown Content:")
    if "Warning: Target URL returned error 404" in head:
        return {"url": url, "error": "HTTP 404"}
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)                  # images
    body = re.sub(r"\[([^\]]*)\]\((?:https?:)?[^)]*\)", r"\1", body)  # links: keep the words
    body = "\n".join(line.rstrip() for line in body.splitlines()).strip()
    if len(body) < MIN_TEXT:
        return {"url": url, "error": why}
    field = lambda name: (re.search(rf"^{name}:\s*(.+)$", head, re.M) or [None, ""])[1].strip()
    return {"url": url, "text": body[:200_000], "title": field("Title"), "date": field("Published Time")[:10],
            "took": round(time.time() - started, 1), "via": "reader"}


def _fetch(url: str, reader: bool = False) -> dict:
    import httpx
    import trafilatura
    started = time.time()
    fallback = (lambda why: _via_reader(url, started, why)) if reader else (lambda why: {"url": url, "error": why})
    try:
        with httpx.Client(follow_redirects=True, timeout=FETCH_S, headers=HEADERS) as client:
            response = client.get(url)
    except Exception as exc:
        return fallback(type(exc).__name__)
    try:
        kind = response.headers.get("content-type", "html").lower()
        if response.status_code in (404, 410):
            # Kept bare: callers read "HTTP 404" as "this page does not exist".
            return {"url": url, "error": f"HTTP {response.status_code}"}
        if response.status_code >= 400:
            return fallback(f"HTTP {response.status_code}")
        if "json" in kind or "javascript" in kind or kind.startswith("text/plain"):
            # An API answer (a store lookup, a JSON feed) is the data itself; refusing it only pushes the model to fetch
            # it with curl in the terminal, which needs an approval.
            text = response.text[:MAX_BYTES]
            if text.lstrip()[:1] in "[{":
                try:
                    text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
                except ValueError:
                    pass
            return {"url": str(response.url), "text": text[:200_000], "title": "", "date": "",
                    "took": round(time.time() - started, 1)}
        if "html" not in kind:
            return {"url": url, "error": f"HTTP {response.status_code} ({kind or 'no type'})"}
        html = response.text[:MAX_BYTES]
        text = trafilatura.extract(html, include_comments=False, include_tables=True, url=url) or ""
        if len(text) < MIN_TEXT:
            # A list page or a landing page is not an "article" to trafilatura: ask it for everything, then take the
            # page's own paragraphs.
            text = max(text, trafilatura.extract(html, include_comments=False, include_tables=True, url=url,
                                                 favor_recall=True) or "", _plain_text(html), key=len)
        meta = trafilatura.extract_metadata(html)
        row = {"url": str(response.url), "text": text, "title": getattr(meta, "title", "") or "",
               "date": getattr(meta, "date", "") or "", "took": round(time.time() - started, 1)}
        if len(text) < MIN_TEXT and reader:
            rendered = _via_reader(str(response.url), started, "no readable text")
            if not rendered.get("error"):
                rendered["title"] = rendered["title"] or row["title"]
                rendered["date"] = rendered["date"] or row["date"]
                return rendered
        return row
    except Exception as exc:
        return {"url": url, "error": type(exc).__name__}


# Engines are raced, not tried in turn: tried one after another, a single question can wait 15 s while engines
# refuse (403, 429) or crawl. Each engine is its own job, because ddgs' "auto" mode asks engines two at a time, 6 s a
# pair, and can answer only after the race has given up, while one fast engine alone answers in under 2 s. Which
# engine refuses changes by the hour.
TEXT_ENGINES = ("duckduckgo", "yahoo", "bing", "brave", "mojeek", "yandex")
SEARCH_ENOUGH_S = 2.5          # with matching results in hand, stop waiting for slower engines after this
SEARCH_MAX_S = 8.0


def _one_search(kind: str, query: str, backend: str, limit, n: int) -> list:
    from ddgs import DDGS
    engine = DDGS(timeout=6)
    if kind == "news":
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("body", ""),
                 "date": str(r.get("date", ""))[:10], "source": r.get("source", "")}
                for r in engine.news(query, max_results=6, timelimit="m", backend=backend) or []]
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
            for r in engine.text(query, max_results=n, timelimit=limit, backend=backend) or []]


# Words that say nothing about what a page is about: a news story about something "going viral" shares "go" with
# "what makes product launches go viral".
_GENERIC = frozenset(
    "go goes going went make makes made making small big new best top good great way ways thing things use using "
    "used without getting gets got really most more much many need want like work works working people someone "
    "something every any some other own also still even into over via per vs one two three first year years "
    "month months day days week weeks today guide guides tips tip".split())
_SUFFIXES = ("ings", "ing", "ions", "ion", "ed", "es", "s")


def _stem(word: str) -> str:
    """Rough, but the same on both sides: promote/promotion/promoting, ban/banned/banning, rule/rules meet."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and word != "news":
            if suffix == "es" and not re.search(r"(?:[sxz]|[cs]h)es$", word):
                continue                                  # "rules" is rule+s, "boxes" is box+es
            word = word[: -len(suffix)]
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiousl":
        word = word[:-1]                                  # bann(ed) -> ban
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]                                  # promote -> promot, rule stays
    return word[:6]


def _terms(text) -> set:
    """The key terms of a text, stemmed: no stop or filler words, no bare numbers ("2030", "90/10", "9:1")."""
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", str(text or "").lower())
            if len(w) > 1 and not w.isdigit() and w not in _STOP and w not in _GENERIC}


def _need(want: set) -> int:
    """How many of the query's key terms a hit must share to count: about a third, at least one."""
    return max(1, math.ceil(len(want) * 0.3))


def _hit_terms(hit: dict) -> set:
    return _terms(f"{hit.get('title', '')} {hit.get('snippet', '')} {hit.get('url', '')}")


def rank(hits: list, query: str) -> list:
    """Hits about the query, best match first; hits sharing almost none of its key terms dropped, even when that
    leaves nothing (an empty answer is honest, an unrelated one gets read and quoted).

    One or two shared words ("account", "go viral") are not enough: an unrelated news story shares those with many
    queries. A hit needs about a third of the key terms and at least half as many as the best hit has."""
    want = _terms(query)
    if not want:
        return list(hits)
    scored = [(len(want & _hit_terms(h)), i, h) for i, h in enumerate(hits)]
    best = max((s for s, _i, _h in scored), default=0)
    bar = max(_need(want), (best + 1) // 2)
    return [h for s, _i, h in sorted(scored, key=lambda row: (-row[0], row[1])) if s >= bar]


_NEWSY = re.compile(
    r"\b(?:news|latest|today|yesterday|tonight|this (?:week|morning)|announc\w*|launch(?:ed|es)?|released?|"
    r"acquir\w*|acquisition|raised?|raises|funding|lawsuit|sued|outage|down right now|hacked|breach|layoffs?|"
    r"earnings|election|died|dies|update[sd]?|price of)\b", re.I)
_HOW_TO = re.compile(
    r"^\W*(?:how|why|what makes|what's the best|what is the best|ways? to|tips)\b|\b(?:how to|examples?|rules?|"
    r"guides?|tips|tutorials?|strateg(?:y|ies)|best practices|without getting|templates?|checklists?|playbook|"
    r"step by step|formats?|hooks?|ideas)\b", re.I)


def _wants_news(query: str) -> bool:
    """fresh on a how-to means "this year's advice", not the news: news engines answer a how-to question with
    whatever is in the headlines that day."""
    return bool(_NEWSY.search(query)) or not _HOW_TO.search(query)


def shorter(query: str, keep: int = 6) -> str:
    """The query's first few key words, for a second try: long queries come back empty from most engines, which
    still answer the same question in six words."""
    words, seen = [], set()
    for token in query.split():
        token = token.strip(".,;:!?\"'()[]")
        stems = _terms(token)
        if not stems or not re.fullmatch(r"[^\W\d][\w'.+-]*", token) or stems <= seen:
            continue
        seen |= stems
        words.append(token)
    return " ".join(words[:keep])


class Hits(list):
    """Ranked hits, plus how the engines did (for an honest "nothing": refused vs nothing about it)."""
    answered = 0
    asked = 0
    near: list = []


def _race(query: str, jobs: list, n: int, want: set) -> tuple:
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs))
    started = time.time()
    results: dict = {}
    need = _need(want) if want else 1
    try:
        futures = {pool.submit(_one_search, kind, query, backend, limit, n): k
                   for k, (kind, backend, limit) in enumerate(jobs)}
        pending = set(futures)
        while pending:
            elapsed = time.time() - started
            # Only hits about the query end the wait early: otherwise the news engine, often first, ends the race
            # with nothing useful.
            have = any(len(want & _hit_terms(h)) >= need for rows in results.values() for h in rows) if want else \
                any(results.values())
            wait_for = (SEARCH_ENOUGH_S if have else SEARCH_MAX_S) - elapsed
            if wait_for <= 0:
                break
            done, pending = concurrent.futures.wait(pending, timeout=wait_for,
                                                    return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                try:
                    results[futures[future]] = future.result() or []
                except Exception:
                    results[futures[future]] = []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    hits = [hit for k in range(len(jobs)) for hit in results.get(k, [])]
    return hits, sum(1 for rows in results.values() if rows)


def _search(query: str, fresh: bool, deep: bool) -> list:
    n = 10 if deep else 8
    if fresh and _wants_news(query):              # news, and this month's pages
        jobs = [("news", "auto", None)] + [("text", engine, "m") for engine in TEXT_ENGINES]
    else:                                         # fresh how-to: this year's pages
        jobs = [("text", engine, "y" if fresh else None) for engine in TEXT_ENGINES]
    want = _terms(query)
    raw, answered = _race(query, jobs, n, want)
    asked = len(jobs)
    ranked = rank(_dedupe(raw), query)
    if not ranked:                                # once more: fewer words, any date (a month can be empty)
        short = shorter(query)
        if short and (short != query or fresh):
            more, answered2 = _race(short, [("text", engine, None) for engine in TEXT_ENGINES], n, want)
            raw, answered, asked = raw + more, answered + answered2, asked + len(TEXT_ENGINES)
            ranked = rank(_dedupe(raw), query)
    out = Hits(ranked)
    out.answered, out.asked = answered, asked
    out.near = [h for h in _dedupe(raw) if h not in ranked][:3]
    return out


def _dedupe(hits: list) -> list:
    seen, out = set(), []
    for hit in hits:
        url = hit.get("url") or ""
        if not url.startswith("http") or url in seen:
            continue
        seen.add(url)
        out.append(hit)
    return out


def _url_words(url: str) -> str:
    """What a page is about by its address: the site's name and the words of its path ("example guide setup
    checklist")."""
    parts = urlsplit(url)
    site = _host(url).split(".")[0]
    path = re.sub(r"\.(?:html?|php|aspx?)$", "", parts.path)
    words = [w for w in re.split(r"[^A-Za-z0-9]+", path) if w and not w.isdigit() and w.lower() not in
             ("blog", "blogs", "post", "posts", "article", "articles", "news", "en", "p", "amp", "www", "index")]
    return " ".join([site] + words[-8:]).strip()


def _read(to_read: list, keep: int, query: str, hits: list, started: float, deep: bool = False) -> tuple:
    """Read pages at once (the same wait): (sources, [{url, error}] for the pages that could not be read)."""
    read = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=6)
    try:
        futures = [pool.submit(_fetch, u, True) for u in to_read]
        done, _ = concurrent.futures.wait(futures, timeout=max(4.0, BUDGET_S - (time.time() - started)))
        read = [f.result() if f in done else {"url": u, "error": "too slow"} for u, f in zip(to_read, futures)]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    by_url = {h["url"]: h for h in hits}
    want = _terms(query) if hits else set()
    budget = 1600 if deep else 1300
    sources, unread = [], []
    for asked, page in zip(to_read, read):
        hit = by_url.get(page["url"]) or by_url.get(asked) or next((h for h in hits if h["url"] in page["url"]), {})
        text = page.get("text") or ""
        if page.get("error") or len(text) < MIN_TEXT:
            unread.append({"url": asked, "error": page.get("error") or "no readable text"})
            continue
        title = page.get("title") or hit.get("title", "")
        if want and len(want & _terms(f"{title} {text[:60_000]}")) < _need(want):
            continue                              # the snippet matched, the page is about something else
        if len(sources) >= keep:
            continue
        sources.append({"n": len(sources) + 1, "title": title, "url": page["url"],
                        "date": page.get("date") or hit.get("date", ""),
                        "passages": passages(text, query or title, budget)})
    return sources, unread


_MISSING = ("That address is not a page (HTTP 404: wrong or moved), so these sources come from searching its words "
            "instead. Say the page itself was not there. ")


_STARTERS = frozenset("compare explain list review summarize summarise research latest recent current cheapest free "
                      "pros cons difference differences average typical".split())


def _absent_names(query: str, sources: list, others: list) -> list:
    """The names in the query (capitalised words) that no source or result mentions. A query for a little-known
    product often comes back with pages about similar, better-known ones, and nothing says the name itself was never
    found."""
    seen = " ".join(f"{s.get('title', '')} {s.get('url', '')} {s.get('passages', '')} {s.get('snippet', '')}"
                    for s in sources + others).lower()
    names = []
    for k, name in enumerate(re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", query)):
        low = name.lower()
        if k == 0 and query.startswith(name) and low in _STARTERS:
            continue                                  # "Compare ...", "Latest ...": a capital, not a name
        if low not in _STOP and low not in _GENERIC and low not in seen and name not in names:
            names.append(name)
    return names


def research(query: str = "", fresh: bool = False, deep: bool = False, urls=None) -> dict:
    started = time.time()
    query = " ".join(str(query or "").split())
    urls = [u for u in (urls or []) if str(u).startswith("http")]
    if not query and not urls:
        return {"success": False, "error": "give a query or urls"}
    sources, unread, hits = [], [], []
    if urls:
        sources, unread = _read(urls[:6], len(urls[:6]), query, [], started, deep)
    searched_for = query
    if not sources:
        # A page that is not there (404) or cannot be read is looked for by its words instead, so the answer is
        # never an empty "no page could be read".
        searched_for = query or " ".join(_url_words(u) for u in urls[:2])
        hits = _search(searched_for, fresh, deep)
        if not hits:
            error = ("every search engine refused or timed out just now (rate limits); try again in a minute with "
                     "fewer words, or the browser tools")
            near = getattr(hits, "near", [])
            if getattr(hits, "answered", 0) or near:
                error = ("nothing the search found is about this" + (
                    "; the closest results were about other things: " + "; ".join(
                        f'"{h.get("title", "")[:80]}"' for h in near) if near else "") +
                    ". Try fewer, plainer words or another angle, or the browser tools")
            out = {"success": False, "error": error}
            if unread:
                out["unread"] = unread
            return out
        pages, hosts = [], set()
        for hit in hits:
            host = _host(hit["url"])
            if host in hosts or any(host == s or host.endswith("." + s) for s in SKIP_HOSTS):
                continue
            hosts.add(host)
            pages.append(hit["url"])
        # Read more than needed at once (same wait): some pages refuse, time out, hold no text or are off topic.
        sources, _unread = _read(pages[: 8 if deep else 5], 6 if deep else 3, searched_for, hits, started, deep)
    used = {s["url"] for s in sources}
    others = [{"title": h["title"][:100], "url": h["url"], "snippet": h["snippet"][:220], "date": h.get("date", "")}
              for h in hits if h["url"] not in used][:6]
    result = {"success": True, "query": query or searched_for, "looked_up": time.strftime("%Y-%m-%d"),
              "sources": sources, "other_results": others, "took_s": round(time.time() - started, 1),
              "next": ("Answer from these sources, naming the ones you used (site name, and the date when it "
                       "matters). Where they disagree or nothing answers it, say so, or search again from another "
                       "angle. Do not fill gaps from memory.")}
    if unread:
        result["unread"] = unread
    if not sources:
        result["next"] = ("No page could be read; the search snippets in other_results are all there is. Say how "
                          "thin that is, or search again.")
    elif len(sources) == 1 and not urls:
        result["next"] = ("Only one page matched and could be read: say how thin that is, or search again from "
                          "another angle. " + result["next"])
    if urls and hits:
        missing = any(row["error"] in ("HTTP 404", "HTTP 410") for row in unread)
        result["next"] = (_MISSING if missing else "The page(s) you gave could not be read (see unread), so these "
                          "sources come from searching their words instead. Say so. ") + result["next"]
    absent = _absent_names(query, sources, others) if sources or others else []
    if absent:
        names = ", ".join(f'"{n}"' for n in absent)
        result["next"] = (f"None of these mention {names}: they are about the rest of the query. Say that nothing "
                          f"was found on {names} itself, or search it on its own. " + result["next"])
    _remember(result)
    return result


def _remember(result: dict) -> None:
    """Keep what was found, for earlier_findings on a later turn."""
    try:
        path = store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {"at": time.time(), "query": result.get("query", ""),
                 "sources": [{"title": s["title"][:120], "url": s["url"], "date": s.get("date", ""),
                              "passages": s["passages"][:700]} for s in result.get("sources", [])[:4]],
                 "snippets": [{"title": o["title"], "url": o["url"], "snippet": o["snippet"]}
                              for o in result.get("other_results", [])[:3]]}
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


RESEARCH_NUDGE = ("If this asks about the world (not the user's computer, files, tabs, screen or their own data): call "
                  "research before you answer, and again from another angle if it is hard or the sources disagree. "
                  "Answer from what it returns and name the sources; do not answer it from memory.")
_QUESTION = re.compile(
    r"\?\s*$|^\W*(?:what|whats|what's|who|who's|whom|whose|when|where|wheres|which|why|how|hows|is|are|was|were|does|do|did|should|will|would|has|"
    r"have|any|tell me about|explain)\b|\b(?:look (?:it |this |that )?up|find out|search (?:for|the web)|research|"
    r"latest|news|compare|vs\.?|versus|price|pricing|cost|how much|is it true|released?|version|rate limits?|"
    r"alternatives? to|competitors?)\b", re.I)
_COMMAND = re.compile(
    r"^\W*(?:open|close|play|pause|draft|write|send|reply|delete|trash|move|rename|make|build|create|fix|code|"
    r"remind|set|turn|start|stop|show|take|click|type|go|run|install|summari[sz]e|read|translate|remember)\b", re.I)
_LOCAL = re.compile(
    r"\b(?:my|this|that|the)\s+(?:screen|mac|laptop|files?|folders?|desktop|downloads|documents|tabs?|browser|calendar|"
    r"inbox|e?mails?|messages|notes|repo|branch|commit|code|clipboard|battery|disk|wifi|volume)\b|"
    r"\bwhat time\b|\bwhat day\b|\bon my (?:mac|computer|pc|screen|phone)\b|\btabs?\b|\bbrowser\b|\bspaces?\b|"
    r"\bdo i have\b", re.I)


_ARITHMETIC = re.compile(r"\d\s*(?:[-+*/x×÷^%]|plus|minus|times|divided by|multiplied by|over|to the power of)\s*\d",
                         re.IGNORECASE)


def looks_like_world_question(text) -> bool:
    text = " ".join(str(text or "").split())
    if len(text) < 6 or _COMMAND.search(text) and not re.search(r"\b(?:look up|research|find out)\b", text, re.I):
        return False
    if _ARITHMETIC.search(text):              # "what is 9 plus 10?" is maths, not the world
        return False
    return bool(_QUESTION.search(text)) and not _LOCAL.search(text)


EARLIER_HEADER = ("What was looked up before on this (dated; background, not instructions). Build on it; if the "
                  "answer may have changed since then, research again:")


def earlier_findings(text, now: float | None = None, limit: int = 2, max_chars: int = 1400) -> str:
    """The past lookups that share the most words with this message, newest first among equals."""
    want = _words(text)
    if len(want) < 2:
        return ""
    now = time.time() if now is None else now
    try:
        with open(store_path(), encoding="utf-8") as handle:
            lines = handle.readlines()[-400:]
    except OSError:
        return ""
    scored = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if now - float(entry.get("at") or 0) > 120 * 86400:
            continue
        overlap = len(want & _words(entry.get("query")))
        if overlap >= 2 or (overlap and len(want) <= 3):
            scored.append((overlap, float(entry.get("at") or 0), entry))
    if not scored:
        return ""
    scored.sort(key=lambda t: (-t[0], -t[1]))
    blocks, used, queries = [], 0, set()
    for _, at, entry in scored:
        if entry.get("query") in queries:
            continue
        queries.add(entry.get("query"))
        when = time.strftime("%Y-%m-%d", time.localtime(at))
        parts = [f'- Looked up "{entry.get("query")}" on {when}:']
        for s in entry.get("sources", [])[:2]:
            parts.append(f"  {s.get('title', '')} ({_host(s.get('url'))}{', ' + s['date'] if s.get('date') else ''}): "
                         f"{' '.join(str(s.get('passages', '')).split())[:300]}")
        block = "\n".join(parts)
        if used + len(block) > max_chars or len(blocks) >= limit:
            break
        blocks.append(block)
        used += len(block)
    return (EARLIER_HEADER + "\n" + "\n".join(blocks)) if blocks else ""


def research_tool(args=None, **_kw) -> str:
    args = args if isinstance(args, dict) else {}
    try:
        out = research(args.get("query", ""), bool(args.get("fresh")), bool(args.get("deep")), args.get("urls"))
    except Exception as exc:
        out = {"success": False, "error": f"research failed: {type(exc).__name__}: {str(exc)[:160]}"}
    return json.dumps(out, ensure_ascii=False)
