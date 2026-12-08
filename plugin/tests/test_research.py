"""pa_research: look it up before answering, for free, and remember what was found. No test reaches the network:
the search engines (ddgs), httpx and trafilatura are all replaced."""
import json
import sys
import time
import types

import pytest

from personal_agent import research

PAGE = ("Intro about nothing in particular, just filler text for the page header and menus.\n\n"
        "Example Cloud gives 50 free requests per day, or 1,000 per day once you have bought $10 of credits.\n\n"
        "Unrelated paragraph about cooking pasta and the weather this week, long enough to count here.\n\n")


@pytest.fixture
def offline(monkeypatch):
    hits = [{"title": f"Result {i}", "url": f"https://site{i}.example/page", "snippet": f"snippet {i}"}
            for i in range(7)]
    hits.insert(0, {"title": "On X", "url": "https://x.com/someone/status/1", "snippet": "a post"})
    monkeypatch.setattr(research, "_search", lambda q, fresh, deep: hits)
    read = []

    def fetch(url, reader=False):
        read.append(url)
        if "site1." in url:
            return {"url": url, "error": "HTTP 403"}
        return {"url": url, "text": PAGE * 3, "title": f"Title of {url}", "date": "2030-01-01"}
    monkeypatch.setattr(research, "_fetch", fetch)
    return read


def test_one_call_returns_the_answering_passages_with_sources(offline):
    out = research.research("example cloud free requests per day")
    assert out["success"] and len(out["sources"]) == 3
    assert all("1,000 per day" in s["passages"] for s in out["sources"])
    assert not any("x.com" in u for u in offline)                 # logged-in sites are for the browser tools
    assert len(offline) == 5 and out["other_results"]
    assert "naming" in out["next"]


def test_what_was_found_comes_back_later_with_its_date(offline):
    research.research("example cloud free requests per day")
    later = research.earlier_findings("remind me, how many free requests per day does example cloud give?")
    assert "example cloud free requests per day" in later and time.strftime("%Y-%m-%d") in later
    assert "research again" in later
    assert research.earlier_findings("draft a note about the garden party") == ""


def test_old_lookups_fade_out(offline):
    research.research("example cloud free requests per day")
    assert research.earlier_findings("example cloud free requests", now=time.time() + 200 * 86400) == ""


@pytest.mark.parametrize("text", [
    "what is the latest python version?", "how much does example cloud pro cost", "who founded example corp",
    "compare acme vs globex", "look up the app store review time these days",
    "whats the best paywall template for mobile apps",
])
def test_world_questions_get_the_research_nudge(text):
    assert research.looks_like_world_question(text)


@pytest.mark.parametrize("text", [
    "open my calendar", "draft a reply to sam", "what time is it", "what is on my screen?",
    "how many tabs do i have open", "fix the login bug in my app", "what is in my downloads folder?", "thanks",
    "how many browser windows do I have?",
])
def test_local_asks_and_commands_do_not(text):
    assert not research.looks_like_world_question(text)


def test_the_tool_never_raises(monkeypatch):
    monkeypatch.setattr(research, "_search", lambda *a: (_ for _ in ()).throw(RuntimeError("rate limited")))
    out = json.loads(research.research_tool({"query": "x y"}))
    assert out["success"] is False and "rate limited" in out["error"]


def test_the_schema_name_is_prefixed():
    assert research.SCHEMA["name"] == "pa_research"


def test_arithmetic_is_not_a_world_question():
    for text in ("what is 9 plus 10?", "what's 17 times 23"):
        assert not research.looks_like_world_question(text), text
    assert research.looks_like_world_question("what's the latest stable python version?")


def test_a_slow_search_engine_does_not_hold_up_the_answer(monkeypatch):
    # Engines tried one after another can take 15 s for one question; they are raced.
    def one(kind, query, backend, limit, n):
        if backend != "yahoo":
            time.sleep(3)                                    # the slow ones
            return [{"title": "anything slow", "url": f"https://slow.example/{backend}", "snippet": ""}]
        return [{"title": "anything fast", "url": "https://fast.example/a", "snippet": ""}]

    monkeypatch.setattr(research, "_one_search", one)
    monkeypatch.setattr(research, "SEARCH_ENOUGH_S", 0.3)
    started = time.time()
    hits = research._search("anything", fresh=False, deep=False)
    assert time.time() - started < 1.5
    assert [h["url"] for h in hits] == ["https://fast.example/a"]


def test_every_engine_failing_gives_no_hits_and_nothing_else_is_tried(monkeypatch):
    monkeypatch.setattr(research, "_one_search", lambda *a: (_ for _ in ()).throw(RuntimeError("429")))
    hits = research._search("anything", fresh=True, deep=False)
    assert hits == [] and hits.answered == 0


def test_hits_that_share_no_word_with_the_query_are_dropped_and_the_best_match_leads():
    hits = [{"title": "Ditch The Tool Shed", "snippet": "space-saving alternative you already own",
             "url": "https://shed.example/a"},
            {"title": "Startups under 30", "snippet": "advice", "url": "https://mag.example/b"},
            {"title": "Note-taking app alternatives for students", "snippet": "after the shutdown",
             "url": "https://notes.example/c"}]
    ranked = research.rank(hits, "note-taking app alternative students lecture notes tool")
    assert ranked[0]["url"] == "https://notes.example/c"
    # Nothing about it is an honest nothing, not unrelated pages read and quoted.
    assert research.rank([{"title": "x", "snippet": "", "url": "https://q.example"}], "zebra") == []


def _fake_client(response):
    class Client:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url):
            return response
    return Client


def test_an_api_answer_is_read_as_data_not_refused(monkeypatch):
    """A JSON answer sent as text/javascript is the data itself; refusing it only pushes the model to curl."""
    class Response:
        status_code = 200
        headers = {"content-type": "text/javascript; charset=utf-8"}
        url = "https://store.example/lookup?id=1"
        text = '{"resultCount": 1, "results": [{"trackName": "Example App", "averageUserRating": 4.9}]}'

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(Client=_fake_client(Response())))
    monkeypatch.setitem(sys.modules, "trafilatura", types.SimpleNamespace())
    row = research._fetch("https://store.example/lookup?id=1")
    assert '"trackName": "Example App"' in row["text"] and "error" not in row
    Response.headers = {"content-type": "image/png"}
    assert research._fetch("https://a.example/x.png")["error"].startswith("HTTP 200")


# ---- off-topic results, recorded shapes of what the engines answer (synthetic) ------------------------------------

NEWS_Q = ("newsletter grow subscribers without spam filters double opt-in rules new sender reputation how creators "
          "promote newsletter without getting flagged 2030")
TIPS_Q = "what makes a short video go viral on social media 2030 small account hook format examples"
LONG_Q = "how to promote a newsletter on forums without getting banned self-promotion 90/10 rule forum rules"
NEWS_A = [
    {"title": "Celebrity's account hacked in crypto pump-and-dump scheme", "url": "https://news.example/hacked",
     "snippet": "The official account was hijacked to promote a scam.", "date": "2030-01-10"},
    {"title": "How to apply for a bank account bonus and earn up to $3,000", "url": "https://bank.example/bonus",
     "snippet": "New account offers this month.", "date": "2030-01-08"},
]
TEXT_A = [
    {"title": "Newsletter Spam Rules: The Complete Reference Guide (2030)",
     "url": "https://mailguide.example/spam-rules",
     "snippet": "Double opt-in, sender reputation for new senders and how to promote without landing in spam filters."},
    {"title": "The Safe Way to Grow Your Newsletter 2030", "url": "https://growmail.example/grow-without-getting-flagged",
     "snippet": "Creators get flagged when they skip double opt-in and the subscribers' rules."},
]
NEWS_B = [
    {"title": "Senator's blunder and a colleague's reaction go viral: best memes from the hearing",
     "url": "https://memes.example/hearing", "snippet": "Viewers shared the clip widely."},
    {"title": "2030-31 football playoff schedule, dates, TV channel, sites", "url": "https://sport.example/a",
     "snippet": ""},
]
TEXT_B = [
    {"title": "How to Make a Viral Short Video in 2030: Structure, Hook, and Format", "url": "https://hooks.example/a",
     "snippet": "Small accounts go viral with a strong first-second hook and a repeatable format. Examples inside."},
    {"title": "Video Hooks: The First Second Is the Whole Video (10 Formulas)", "url": "https://formulas.example/b",
     "snippet": "Hook examples creators use on social media."},
]


def test_unrelated_news_is_dropped_even_when_nothing_else_matches():
    """One or two shared words ("account", "go viral") are not enough to make a news story a source."""
    assert research.rank(NEWS_A, NEWS_Q) == []
    assert research.rank(NEWS_B, TIPS_Q) == []
    assert [h["url"] for h in research.rank(NEWS_A + TEXT_A, NEWS_Q)] == [h["url"] for h in TEXT_A]
    ranked = research.rank(NEWS_B + TEXT_B, TIPS_Q)
    assert ranked[0]["url"] == "https://hooks.example/a" and "memes.example" not in str(ranked)


def test_word_forms_meet_so_good_hits_count():
    stem = research._stem
    assert stem("promote") == stem("promotion") == stem("promoting")
    assert stem("ban") == stem("banned") == stem("banning")
    assert stem("rules") == stem("rule") and stem("videos") == stem("video") and stem("news") == "news"
    assert research._terms("2030 90/10 9:1 go viral") == {"viral"}


def _record_jobs(monkeypatch, answer):
    jobs = []

    def one(kind, query, backend, limit, n):
        jobs.append((kind, query, backend, limit))
        rows = answer(kind, query, backend, limit)
        if not rows:
            raise RuntimeError("No results found.")             # what ddgs raises
        return rows
    monkeypatch.setattr(research, "_one_search", one)
    monkeypatch.setattr(research, "SEARCH_ENOUGH_S", 0.2)
    return jobs


def test_engine_rows_keep_their_address(monkeypatch):
    """ddgs gives a text result's address as "href" and a news story's as "url"; a hit without one is never read."""
    class DDGS:
        def __init__(self, **_kw):
            pass

        def text(self, query, **_kw):
            return [{"title": "T", "href": "https://t.example/a", "body": "b"}]

        def news(self, query, **_kw):
            return [{"title": "N", "url": "https://n.example/b", "body": "b", "date": "2030-01-10T09:00:00"}]
    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=DDGS))
    assert research._one_search("text", "q", "bing", None, 8)[0]["url"] == "https://t.example/a"
    news = research._one_search("news", "q", "auto", None, 8)[0]
    assert news["url"] == "https://n.example/b" and news["date"] == "2030-01-10"


def test_fresh_on_a_how_to_means_this_year_not_the_news(monkeypatch):
    jobs = _record_jobs(monkeypatch, lambda kind, q, b, limit: NEWS_B if kind == "news" else TEXT_B)
    hits = research._search(TIPS_Q, fresh=True, deep=False)
    assert not any(kind == "news" for kind, *_ in jobs) and {limit for *_, limit in jobs} == {"y"}
    assert hits and hits[0]["url"] == "https://hooks.example/a"
    jobs.clear()
    research._search("latest news on the Example Corp device launch", fresh=True, deep=False)
    assert ("news", "latest news on the Example Corp device launch", "auto", None) in jobs


def test_news_answering_first_does_not_end_the_wait(monkeypatch):
    """Only hits about the query end the race early: fast unrelated news is not all that is waited for."""
    def answer(kind, q, backend, limit):
        if kind == "news":
            return NEWS_A
        time.sleep(0.6)
        return TEXT_A if backend == "bing" else []
    _record_jobs(monkeypatch, answer)
    hits = research._search(NEWS_Q + " latest news", fresh=True, deep=False)
    assert [h["url"] for h in hits] == [h["url"] for h in TEXT_A]


def test_a_long_query_that_finds_nothing_is_tried_again_shorter(monkeypatch):
    jobs = _record_jobs(monkeypatch, lambda kind, q, b, limit: TEXT_A if len(q.split()) <= 6 else [])
    hits = research._search(LONG_Q, fresh=False, deep=False)
    short = research.shorter(LONG_Q)
    assert short == "promote newsletter forums banned self-promotion rule"
    assert {q for _k, q, *_ in jobs} == {LONG_Q, short}
    assert {h["url"] for h in hits} == {h["url"] for h in TEXT_A}


def test_each_engine_is_its_own_job(monkeypatch):
    """One engine alone may answer in under 2 s while ddgs' "auto" mode would still be asking two at a time."""
    jobs = _record_jobs(monkeypatch, lambda kind, q, b, limit: [
        {"title": "HomeChefs: real home cooked meals near you", "url": "https://homechefs.example/",
         "snippet": "Order food from home chefs near you."}] if b == "duckduckgo" else [])
    hits = research._search("Zentrix app home chefs food marketplace", fresh=False, deep=False)
    assert hits and {b for _k, _q, b, _l in jobs} >= {"duckduckgo", "yahoo", "bing"} and "auto" not in str(jobs)


def test_nothing_found_says_why(monkeypatch):
    _record_jobs(monkeypatch, lambda *a: [])
    out = research.research(LONG_Q)
    assert out["success"] is False and "refused or timed out" in out["error"]
    _record_jobs(monkeypatch, lambda kind, *a: NEWS_A)
    out = research.research(NEWS_Q)
    assert out["success"] is False and "nothing the search found is about this" in out["error"]
    assert "Celebrity's account hacked" in out["error"]                 # named as off topic, not read as a source


class _Response:
    def __init__(self, url, status=200, text="", kind="text/html; charset=utf-8"):
        self.url, self.status_code, self.text, self.headers = url, status, text, {"content-type": kind}


def _fake_web(monkeypatch, pages: dict, article: str = ""):
    """httpx and trafilatura stand-ins: `pages` maps a URL to a _Response; trafilatura finds `article` (or no
    article) in every page, which is what it does with list pages and script-built ones."""
    asked = []

    class Client:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url):
            asked.append(url)
            return pages.get(url) or _Response(url, 404, "<title>Page Not Found</title>")

    meta = types.SimpleNamespace(title="From the page", date="2030-01-01")
    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(Client=Client))
    monkeypatch.setitem(sys.modules, "trafilatura", types.SimpleNamespace(
        extract=lambda html, **kw: article, extract_metadata=lambda html: meta))
    return asked


LIST_PAGE = ("<html><head><meta name=\"description\" content=\"Twenty viral video examples and why they worked.\">"
             "<script>var junk = 1;</script></head><body><nav>Home Pricing</nav>"
             + "".join(f"<h2>Example {i}: the contrarian hook</h2><p>This short video went viral because the first "
                       f"second made a bold claim and the format was a short list ({i}).</p>" for i in range(6))
             + "</body></html>")


def test_a_page_with_no_article_is_read_from_its_own_paragraphs(monkeypatch):
    _fake_web(monkeypatch, {"https://list.example/": _Response("https://list.example/", 200, LIST_PAGE)})
    row = research._fetch("https://list.example/")
    assert "error" not in row and "contrarian hook" in row["text"] and "var junk" not in row["text"]
    assert "Twenty viral video examples" in row["text"] and len(row["text"]) >= research.MIN_TEXT


def test_a_script_built_or_walled_page_goes_through_the_free_reader(monkeypatch):
    reader_text = ("Title: Viral videos\nURL Source: https://app.example/x\nPublished Time: 2030-01-02T10:00:00Z\n"
                   "Markdown Content:\n![logo](https://app.example/l.svg)\n" + "A [hook](https://a.example) that "
                   "made the video travel. " * 20)
    pages = {"https://app.example/x": _Response("https://app.example/x", 200, "<div id=root></div>"),
             "https://walled.example/y": _Response("https://walled.example/y", 403, "Just a moment..."),
             research.READER + "https://app.example/x": _Response("r", 200, reader_text, "text/plain"),
             research.READER + "https://walled.example/y": _Response("r", 200, reader_text, "text/plain")}
    asked = _fake_web(monkeypatch, pages)
    row = research._fetch("https://app.example/x", reader=True)
    assert row.get("via") == "reader" and "A hook that made the video travel" in row["text"]
    assert row["title"] == "Viral videos" and row["date"] == "2030-01-02" and "logo" not in row["text"]
    assert research._fetch("https://walled.example/y", reader=True).get("via") == "reader"
    asked.clear()
    # Plain reads never use it, nor does a page that is not there.
    assert research._fetch("https://walled.example/y")["error"] == "HTTP 403"
    assert research._fetch("https://gone.example/z", reader=True)["error"] == "HTTP 404"
    assert not any(u.startswith(research.READER) for u in asked)
    monkeypatch.setenv("PA_RESEARCH_READER", "0")
    assert research._fetch("https://walled.example/y", reader=True)["error"] == "HTTP 403"


def test_a_page_that_is_not_there_is_looked_for_by_its_words(monkeypatch):
    searched = []

    def search(query, fresh, deep):
        searched.append(query)
        return list(TEXT_B)

    def fetch(url, reader=False):
        if "blogtool" in url:
            return {"url": url, "error": "HTTP 404"}
        return {"url": url, "title": "Viral video examples", "date": "",
                "text": "These viral video examples share one hook format creators reuse. " * 10}
    monkeypatch.setattr(research, "_search", search)
    monkeypatch.setattr(research, "_fetch", fetch)
    out = research.research(urls=["https://blogtool.example/blog/viral-video-examples"])
    assert searched == ["blogtool viral video examples"]
    assert out["success"] and len(out["sources"]) == 2
    assert out["unread"] == [{"url": "https://blogtool.example/blog/viral-video-examples", "error": "HTTP 404"}]
    assert out["next"].startswith("That address is not a page (HTTP 404")


def test_a_source_whose_page_is_about_something_else_is_left_out(offline, monkeypatch):
    def fetch(url, reader=False):
        if "site2." in url:
            return {"url": url, "title": "Pasta", "date": "", "text": "Cooking pasta this week at home. " * 20}
        return {"url": url, "text": PAGE * 3, "title": "Example Cloud limits", "date": "2030-01-01"}
    monkeypatch.setattr(research, "_fetch", fetch)
    out = research.research("example cloud free requests per day")
    assert out["success"] and not any("site2." in s["url"] for s in out["sources"])


def test_a_name_no_result_mentions_is_said_out_loud(offline, monkeypatch):
    page = "Home chefs sell food on this marketplace app; order home cooked meals near you. " * 6
    monkeypatch.setattr(research, "_fetch", lambda url, reader=False: {
        "url": url, "title": "Home Chef - Apps", "date": "", "text": page})
    out = research.research("Zentrix app home chefs food marketplace")
    assert out["success"] and out["next"].startswith('None of these mention "Zentrix"')
    out = research.research("example cloud free requests per day")
    assert "None of these mention" not in out["next"]
    assert research._absent_names("Compare home chefs apps", [{"title": "Home chefs apps"}], []) == []


def test_one_matching_page_is_called_thin(offline, monkeypatch):
    def fetch(url, reader=False):
        if "site0." in url:
            return {"url": url, "text": PAGE * 3, "title": "Example Cloud limits", "date": ""}
        return {"url": url, "error": "HTTP 403"}
    monkeypatch.setattr(research, "_fetch", fetch)
    out = research.research("example cloud free requests per day")
    assert len(out["sources"]) == 1 and out["next"].startswith("Only one page matched")


def test_lookups_are_kept_in_app_support(offline):
    import os
    research.research("example cloud free requests per day")
    assert research.store_path().startswith(os.environ["PA_APP_SUPPORT"])
    with open(research.store_path(), encoding="utf-8") as handle:
        assert json.loads(handle.readline())["query"] == "example cloud free requests per day"
