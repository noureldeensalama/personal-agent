"""Text for the phone: panel cards as plain lines, markdown made plain, the files a task names (phone.py), and the
light-HTML message cards (phone_cards.py)."""
import phone
import phone_cards


# ---- panel cards as text ------------------------------------------------------------------------------------------

def test_stats_card_reads_as_lines():
    text = ('Signups are up.\n```card\n{"type":"stats","title":"This week","items":[{"label":"Signups","value":"128",'
            '"delta":"+12%"},{"label":"Churn","value":"2%"}]}\n```')
    out = phone.cards_as_text(text)
    assert "```" not in out and "{" not in out
    assert "This week" in out and "Signups: 128 (+12%)" in out and "Churn: 2%" in out
    assert out.startswith("Signups are up.")


def test_table_list_steps_and_choices():
    out = phone.cards_as_text(
        '```card\n{"type":"table","columns":["Plan","Price"],"rows":[["Pro","$9"],["Team","$29"]]}\n```\n'
        '```card\n{"type":"list","items":[{"title":"Docs","sub":"reference","url":"https://example.com"}]}\n```\n'
        '```card\n{"type":"steps","items":[{"text":"Draft","state":"done"},{"text":"Review","state":"todo"}]}\n```\n'
        '```card\n{"type":"choices","items":["Go","Cancel"]}\n```')
    assert "Plan | Price" in out and "Pro | $9" in out
    assert "Docs — reference (https://example.com)" in out
    assert "✓ Draft" in out and "○ Review" in out
    assert "Reply: Go / Cancel" in out


def test_chart_and_broken_cards():
    out = phone.cards_as_text('```card\n{"type":"chart","labels":["Mon","Tue"],"series":[{"name":"Visits",'
                              '"values":[3,5]}]}\n```')
    assert "Visits: Mon 3, Tue 5" in out
    assert phone.cards_as_text("Hi.\n```card\n{not json\n```").strip() == "Hi."


def test_other_code_blocks_are_left_alone():
    text = "Run this:\n```bash\nls\n```"
    assert phone.cards_as_text(text) == text


def test_dashboard_timeline_gauge_image_and_html_pages():
    out = phone.cards_as_text(
        'Here.\n```card\n{"type":"dashboard","title":"Acme Corp","widgets":['
        '{"type":"stats","items":[{"label":"Signups","value":"128"}]},'
        '{"type":"gauge","label":"Activation","value":61,"max":100,"unit":"%"},'
        '{"type":"timeline","items":[{"time":"09:00","title":"Standup","state":"done"},'
        '{"time":"14:00","title":"Demo","state":"next"}]},'
        '{"type":"image","url":"https://example.com/a.png","caption":"Funnel"}]}\n```\n'
        '```html\n<html><head><title>Runway calculator</title></head><body><script>1</script></body></html>\n```')
    assert "Acme Corp" in out and "Signups: 128" in out and "Activation: 61% of 100%" in out
    assert "✓ 09:00 Standup" in out and "• 14:00 Demo" in out and "Funnel https://example.com/a.png" in out
    assert "[Interactive view: Runway calculator — open the desktop app to use it]" in out
    assert "<script>" not in out and "{" not in out


# ---- markdown made plain -------------------------------------------------------------------------------------------

def test_markdown_goes_plain():
    assert phone.plain("**Signups:** 48 accounts") == "Signups: 48 accounts"
    assert phone.plain("## Your week\n* 3 signups\n- 1 order") == "Your week\n• 3 signups\n• 1 order"
    assert phone.plain("run `make test` now") == "run make test now"
    assert phone.plain("see [the post](https://example.com/p/1)") == "see the post (https://example.com/p/1)"
    assert phone.plain("It's __really__ live.") == "It's really live."


def test_text_in_a_code_block_stays_exactly_as_written():
    draft = "tbh **thats** the part\n- i care about\n## most `lol`"
    assert phone.plain("To Sam:\n```\n" + draft + "\n```\nOK?") == "To Sam:\n" + draft + "\nOK?"
    assert phone.plain("```text\n* one\n```") == "* one"


def test_stars_in_code_numbers_and_links_stay():
    assert phone.plain("call `f(**kwargs)` or `g(**opts)`") == "call f(**kwargs) or g(**opts)"
    for text in ("2**10 is 1024 and 2**11 is 2048", "Use a**b or c**d.", "https://a.example/**x**/y loads",
                 "> **their** note, as written"):
        assert phone.plain(text) == text
    assert phone.plain("**Signups:** 48 and **2** new; see `a**b`") == "Signups: 48 and 2 new; see a**b"


def test_what_has_no_markdown_is_left_alone():
    for text in ("Stopped; what was left is back as notes.", "Edit pkg/__init__.py", "2 * 3 = 6",
                 "-5 degrees", "https://example.com/a_b_c?x=1"):
        assert phone.plain(text) == text


def test_long_text_is_cut_at_line_ends():
    text = "\n".join(f"line {n}" for n in range(1000))
    parts = phone.chunks(text, limit=200)
    assert all(len(p) <= 200 for p in parts)
    assert "\n".join(parts).split() == text.split()
    assert phone.chunks("   ") == []


# ---- the files a task names ----------------------------------------------------------------------------------------

def test_files_named_by_full_path_are_found_in_order(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    report = tmp_path / "Documents" / "R" / "quarterly-update.md"
    report.parent.mkdir(parents=True)
    report.write_text("# report")
    doc = tmp_path / "out.docx"
    doc.write_text("x")
    answer = (f"The report is at ~/Documents/R/quarterly-update.md. Also {doc}, and ~/Documents/R/missing.md "
              "(not written), and the empty https://example.com/page.html link.")
    assert phone.named_files(answer) == [str(report), str(doc)]
    assert phone.named_files("nothing named here") == []


def test_deliverables_prefer_what_the_answer_names_and_skip_scratch(tmp_path):
    (tmp_path / "summary.md").write_text("done")
    (tmp_path / "size.done").write_text("1")
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / "empty.txt").write_text("")
    assert phone.deliverables(str(tmp_path)) == [str(tmp_path / "summary.md")]
    (tmp_path / "chart.png").write_bytes(b"png")
    assert phone.deliverables(str(tmp_path), named="See chart.png") == [str(tmp_path / "chart.png")]


# ---- light-HTML cards ----------------------------------------------------------------------------------------------

def test_esc_escapes_only_what_the_html_needs():
    assert phone_cards.esc('a<b>&"c"\'') == 'a&lt;b&gt;&amp;"c"\''
    assert phone_cards.esc(None) == ""


def test_strip_html_drops_tags_and_unescapes():
    assert phone_cards.strip_html("<b>✅ 7 of 7</b>\n<blockquote expandable>a &lt;b&gt; &amp; c</blockquote>") == (
        "✅ 7 of 7\na <b> & c")


def test_card_headline_lines_and_numbers_in_bold():
    text, buttons = phone_cards.card("✅", "7 of 7 done", ["Files 3 · Notes 4", "Cost $1,234.50 or 15%"],
                                     buttons=[("Go", "stop", "t-1")])
    assert text.split("\n")[0] == "<b>✅ 7 of 7 done</b>"
    assert "Files <b>3</b> · Notes <b>4</b>" in text
    assert "<b>$1,234.50</b> or <b>15%</b>" in text
    assert buttons == [("Go", "stop", "t-1")]
    assert phone_cards.is_card(text) and not phone_cards.is_card("plain text")


def test_card_time_and_words_with_digits_are_not_split_into_bold_bits():
    text, _ = phone_cards.card("⚠️", "Paused", ["Retrying 15:40 on host2, 7."])
    assert "15:40" in text and "<b>15</b>" not in text and "host2" in text
    assert "<b>7</b>." in text


def test_card_escapes_values_before_adding_tags():
    text, _ = phone_cards.card("⚠️", 'Site <b>&"x"', ["@a<b> & 'c' 5"], details="raw <i>&</i>")
    assert "<b>⚠️ Site &lt;b&gt;&amp;\"x\"</b>" in text
    assert "@a&lt;b&gt; &amp; 'c' <b>5</b>" in text
    assert "<blockquote expandable>raw &lt;i&gt;&amp;&lt;/i&gt;</blockquote>" in text
    assert "<i>" not in text


def test_card_keeps_three_lines_and_folds_the_rest_into_details():
    text, _ = phone_cards.card("🩹", "Fixed", ["one", "two", "three", "four", "five"])
    body = text.split("<blockquote expandable>")[0]
    assert body.strip().count("\n") == 3 and "four" not in body
    folded = text.split("<blockquote expandable>")[1]
    assert "four" in folded and "five" in folded and folded.endswith("</blockquote>")
    assert phone_cards.folded(text) == "four\nfive"
    assert phone_cards.folded("no card") == "no card"


def test_card_details_are_an_expandable_blockquote_only_when_present():
    with_details, _ = phone_cards.card("🩹", "H", ["a"], details="more")
    assert with_details.endswith("<blockquote expandable>more</blockquote>")
    without, _ = phone_cards.card("🩹", "H", ["a"])
    assert "blockquote" not in without
    assert phone_cards.card("🩹", "H")[0] == "<b>🩹 H</b>"


def test_card_never_passes_4096_and_trims_details_first():
    text, _ = phone_cards.card("🩹", "Head", ["keep this line"], details="<&>" * 3000)
    assert len(text) <= 4096 and "keep this line" in text and text.endswith("</blockquote>")
    assert "&lt;&amp;&gt;" in text and "&lt;&amp;&g</" not in text        # no entity cut in half
    text, _ = phone_cards.card("🩹", "Head" * 2000, ["line " * 1500, "b " * 1500, "c " * 1500], details="d" * 5000)
    assert len(text) <= 4096 and text.startswith("<b>🩹 ") and text.count("<b>") == text.count("</b>")
    assert "<" not in phone_cards.strip_html(text)
