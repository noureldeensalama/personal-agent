"""files: find, read, organize (with undo) and write documents, for the agent, from one terminal helper."""
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

import pytest

from personal_agent import files


def quartz_available():
    try:
        import Quartz  # noqa: F401
        return hasattr(Quartz, "PDFDocument")
    except Exception:
        return False


def _make_test_pdf(path, page_texts):
    """A tiny real PDF (Helvetica text, one page per string); no frameworks needed."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in page_texts:
        stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_id = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
                       f"/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(len(objects))
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    with open(path, "wb") as handle:
        handle.write(out)


# ---- finding -----------------------------------------------------------------------------------------------

def test_the_spotlight_query_matches_name_or_content_with_kind_and_age():
    # Each word must be in the name on its own: "acme growth plan volume 2" has to find
    # Acme_Growth_Plan_Volume_2.docx, which a whole-phrase match misses.
    q = files.build_query("invoice march", kind="pdf", since_days=7)
    assert '(kMDItemDisplayName == "*invoice*"cd && kMDItemDisplayName == "*march*"cd)' in q
    assert 'kMDItemTextContent == "invoice march"cdw' in q
    assert 'kMDItemContentTypeTree == "com.adobe.pdf"' in q
    assert "kMDItemFSContentChangeDate >= $time.today(-7)" in q
    assert files.build_query("x") == '((kMDItemDisplayName == "*x*"cd) || kMDItemTextContent == "x"cdw)'


def test_quotes_in_the_query_cannot_break_out():
    assert '\\"' in files.build_query('say "hi"')


def test_find_ranks_newest_first_and_skips_library_noise(tmp_path, monkeypatch):
    old, new = tmp_path / "old.pdf", tmp_path / "new.pdf"
    for p in (old, new):
        p.write_bytes(b"%PDF")
    os.utime(old, (time.time() - 86400 * 3,) * 2)
    noise = Path(os.path.expanduser("~/Library/Caches/x.pdf"))
    monkeypatch.setattr(files, "_mdfind", lambda query, where=None: [str(old), str(noise), str(new)])
    rows = files.find("report", limit=10)
    assert [r["path"] for r in rows] == [str(new), str(old)]


# ---- reading -----------------------------------------------------------------------------------------------

def _zip(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in members.items():
            z.writestr(name, text)


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def test_word_documents_keep_paragraphs_and_tables(tmp_path):
    doc = tmp_path / "brief.docx"
    _zip(doc, {"word/document.xml": f'<w:document {W}><w:body>'
               '<w:p><w:r><w:t>Launch plan</w:t></w:r></w:p>'
               '<w:p><w:r><w:t xml:space="preserve">Price: </w:t></w:r><w:r><w:t>$29</w:t></w:r></w:p>'
               '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Tier</w:t></w:r></w:p></w:tc>'
               '<w:tc><w:p><w:r><w:t>Cost</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
               '</w:body></w:document>'})
    text = files.read_text(str(doc))
    assert "Launch plan" in text and "Price: $29" in text and "Tier | Cost" in text


def test_slides_are_read_in_order(tmp_path):
    deck = tmp_path / "pitch.pptx"
    slide = lambda t: f'<p:sld xmlns:p="x" {A}><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'
    _zip(deck, {"ppt/slides/slide10.xml": slide("Ten"), "ppt/slides/slide2.xml": slide("Two"),
                "ppt/slides/slide1.xml": slide("One")})
    text = files.read_text(str(deck))
    assert text.index("One") < text.index("Two") < text.index("Ten") and "--- slide 2 ---" in text


def test_spreadsheets_become_rows(tmp_path):
    book = tmp_path / "metrics.xlsx"
    _zip(book, {
        "xl/workbook.xml": f'<workbook {S} xmlns:r="r"><sheets><sheet name="Signups" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/sharedStrings.xml": f'<sst {S}><si><t>Day</t></si><si><t>Count</t></si><si><t>Mon</t></si></sst>',
        "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42</v></c></row>'
        '</sheetData></worksheet>'})
    text = files.read_text(str(book))
    assert "=== sheet: Signups ===" in text and "Day,Count" in text and "Mon,42" in text


def test_plain_text_and_code_are_read_as_is(tmp_path):
    src = tmp_path / "main.py"
    src.write_text("print('hi')\n")
    assert files.read_text(str(src)) == "print('hi')\n"


@pytest.mark.skipif(not quartz_available(), reason="needs macOS Quartz")
def test_pdfs_are_read_page_by_page(tmp_path):
    pdf = tmp_path / "notes.pdf"
    _make_test_pdf(str(pdf), ["First page words", "Second page words"])
    text = files.read_text(str(pdf))
    assert "First page words" in text and "Second page words" in text and "--- page 2 ---" in text
    assert "Second" not in files.read_text(str(pdf), pages="1")


def test_long_text_is_cut_and_says_so(tmp_path):
    src = tmp_path / "big.txt"
    src.write_text("x" * 5000)
    out = files.bounded(files.read_text(str(src)), 1000)
    assert len(out) < 1200 and "4000 more characters" in out


def test_page_ranges_parse():
    assert files.page_numbers("1-3,5", 9) == [1, 2, 3, 5]
    assert files.page_numbers("", 3) == [1, 2, 3]
    assert files.page_numbers("8-20", 9) == [8, 9]


# ---- organizing, with undo ---------------------------------------------------------------------------------

@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(files, "TRASH", str(tmp_path / "Trash"))
    os.makedirs(tmp_path / "Trash")
    return tmp_path


def test_move_rename_trash_and_undo_them_all(journal):
    downloads = journal / "Downloads"
    downloads.mkdir()
    (downloads / "invoice.pdf").write_text("pdf")
    (downloads / "junk.dmg").write_text("dmg")
    target = journal / "Invoices"
    files.mkdir(str(target))
    files.move([str(downloads / "invoice.pdf")], str(target))
    files.rename(str(target / "invoice.pdf"), "2030-01 invoice.pdf")
    files.trash([str(downloads / "junk.dmg")])
    assert (target / "2030-01 invoice.pdf").exists() and not (downloads / "junk.dmg").exists()
    assert list((journal / "Trash").iterdir()), "trash is a move, never a delete"
    undone = files.undo(4)
    assert len(undone) == 4
    assert (downloads / "invoice.pdf").exists() and (downloads / "junk.dmg").exists() and not target.exists()


def test_nothing_is_ever_overwritten(journal):
    a, b = journal / "a", journal / "b"
    a.mkdir(), b.mkdir()
    (a / "f.txt").write_text("one")
    (b / "f.txt").write_text("two")
    files.move([str(a / "f.txt")], str(b))
    assert (b / "f.txt").read_text() == "two" and (b / "f (2).txt").read_text() == "one"


@pytest.mark.parametrize("path", ["/System/Library/x", "/usr/bin/ls", "~/Library/Preferences/x.plist", "/repo/.git/config"])
def test_system_and_git_internals_are_refused(journal, path):
    with pytest.raises(files.Refused):
        files.trash([os.path.expanduser(path)])


# ---- writing -----------------------------------------------------------------------------------------------

def test_a_spreadsheet_is_written_from_csv_and_reads_back(tmp_path):
    csv = tmp_path / "rows.csv"
    csv.write_text("Day,Count\nMon,42\n")
    out = tmp_path / "rows.xlsx"
    files.write(str(out), str(csv))
    assert "Day,Count" in files.read_text(str(out)) and "Mon,42" in files.read_text(str(out))


@pytest.mark.skipif(not shutil.which("pandoc"), reason="needs pandoc")
def test_a_word_document_is_written_from_markdown_and_reads_back(tmp_path):
    md = tmp_path / "brief.md"
    md.write_text("# Launch\n\nPrice is **$29**.\n")
    out = tmp_path / "brief.docx"
    files.write(str(out), str(md))
    text = files.read_text(str(out))
    assert "Launch" in text and "Price is $29." in text


def test_the_cli_prints_json_for_find_and_text_for_read(tmp_path, monkeypatch, capsys):
    note = tmp_path / "n.txt"
    note.write_text("hello")
    monkeypatch.setattr(files, "_mdfind", lambda query, where=None: [str(note)])
    assert files.main(["find", "hello"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["path"] == str(note)
    assert files.main(["read", str(note)]) == 0
    assert "hello" in capsys.readouterr().out


def test_a_written_sheet_opens_ready_to_read(tmp_path):
    """A table sheet comes with a frozen header, filters, styles and sized columns."""
    out = tmp_path / "s.xlsx"
    files._write_xlsx(str(out), [["name", "followers"], ["Sam", "1400"]])
    sheet = zipfile.ZipFile(out).read("xl/worksheets/sheet1.xml").decode()
    assert 'state="frozen"' in sheet and 'ySplit="1"' in sheet and '<autoFilter ref="A1:B2"/>' in sheet
    assert ' s="1"' in sheet and "<cols>" in sheet and "xl/styles.xml" in zipfile.ZipFile(out).namelist()


def _cells(out, sheet=1):
    return zipfile.ZipFile(out).read(f"xl/worksheets/sheet{sheet}.xml").decode()


def test_a_whole_workbook_is_written_in_one_call_from_a_json_book(journal):
    """A whole deliverable (README, a data sheet with dropdowns and links, summary formulas) in one call, every cell
    typed: quantities as numbers, dates as dates, phones and long ids as text, links clickable."""
    (journal / "contacts.csv").write_text(
        "﻿contact_id,name,phone,account_id,last_seen,orders,link,outcome\n"
        "C-001,Alex,01234567890,1234567890123456,2030-01-15,3500,https://example.com/accounts/1/?a=1&b=2,\n",
        encoding="utf-8")
    (journal / "book.json").write_text(json.dumps({"sheets": [
        {"name": "README", "header": False, "rows": [["Acme Corp contacts"], ["Reference date", "2030-01-15"]]},
        {"name": "Contacts", "csv": "contacts.csv", "freeze": "C2", "lists": {"outcome": ["no answer", "interested"]}},
        {"name": "Summary", "rows": [["area", "contacts"], ["North", "=COUNTIF(Contacts!$B$2:$B$9,A2)"],
                                     ["'=x", "'0123"]]},
    ]}, ensure_ascii=False), encoding="utf-8")
    out = files.write(str(journal / "master.xlsx"), str(journal / "book.json"))
    book = zipfile.ZipFile(out)
    workbook = book.read("xl/workbook.xml").decode()
    assert '<sheet name="README"' in workbook and 'name="Summary"' in workbook
    readme, contacts, summary = _cells(out, 1), _cells(out, 2), _cells(out, 3)
    assert "autoFilter" not in readme and "frozen" not in readme and ' s="5"' in readme, "a notes sheet, bold keys"
    assert 'xSplit="2" ySplit="1"' in contacts and '<autoFilter ref="A1:H2"/>' in contacts and ' s="1"' in contacts
    assert "contact_id" in contacts and "﻿" not in contacts, "a BOM is not part of the first header"
    assert ">01234567890<" in contacts and ">1234567890123456<" in contacts, \
        "phones keep their 0 and long ids every digit: both stay text"
    assert "<v>1234567890</v>" not in contacts
    assert '<c r="F2"><v>3500</v></c>' in contacts, "a quantity is a number"
    assert '<c r="E2" s="2"><v>47498</v></c>' in contacts, "a date is a real date"
    assert '<hyperlink ref="G2" r:id="rId1"/>' in contacts and "&amp;b=2" in book.read(
        "xl/worksheets/_rels/sheet2.xml.rels").decode()
    assert 'sqref="H2:H1002"><formula1>"no answer,interested"</formula1>' in contacts
    assert "<f>COUNTIF(Contacts!$B$2:$B$9,A2)</f>" in summary and ">=x<" in summary and ">0123<" in summary
    assert "1F3A5F" in book.read("xl/styles.xml").decode()
    text = files.read_text(out)
    assert "Reference date,2030-01-15" in text
    assert "C-001,Alex,01234567890,1234567890123456,2030-01-15,3500" in text
    assert 'North,"=COUNTIF(Contacts!$B$2:$B$9,A2)"' in text, "a read shows the formula, so a check can see it"


def test_a_scraped_control_character_cannot_break_the_file(tmp_path):
    out = tmp_path / "s.xlsx"
    files._write_xlsx(str(out), [["name"], ["\x01� Café Zoë group \x0b"]])
    from xml.etree import ElementTree as ET
    ET.fromstring(_cells(out))                                   # well-formed: Excel opens it without "repair"
    assert "Café Zoë group" in _cells(out) and "�" not in _cells(out)


def test_updating_the_master_file_replaces_it_instead_of_adding_a_copy(journal):
    """Without --replace a second pass made 'x (2).xlsx'; with it the one file is updated and the old copy is in the
    Trash, where `files undo` can bring it back."""
    src = journal / "rows.csv"
    src.write_text("a,b\n1,2\n")
    first = files.write(str(journal / "master.xlsx"), str(src))
    src.write_text("a,b\n1,2\n3,4\n")
    assert files.write(str(journal / "master.xlsx"), str(src)).endswith("master (2).xlsx")
    again = files.write(str(journal / "master.xlsx"), str(src), replace=True)
    assert again == first and "3,4" in files.read_text(again)
    assert os.listdir(journal / "Trash") == ["master.xlsx"]
    assert not [n for n in os.listdir(journal) if n.startswith(".")], "no half-written part file is left behind"


def test_the_cli_takes_replace_and_says_when_it_made_a_second_file(journal, capsys):
    src = journal / "rows.csv"
    src.write_text("a\n1\n")
    out = str(journal / "m.xlsx")
    assert files.main(["write", out, "--from", str(src)]) == 0
    assert files.main(["write", out, "--from", str(src)]) == 0
    assert "--replace" in capsys.readouterr().err
    assert files.main(["write", out, "--replace", "--from", str(src)]) == 0
    assert capsys.readouterr().out.strip() == out


def test_one_undo_after_replace_puts_the_old_file_back(journal):
    src = journal / "rows.csv"
    src.write_text("a\nold\n")
    out = files.write(str(journal / "m.xlsx"), str(src))
    src.write_text("a\nnew\n")
    files.write(out, str(src), replace=True)
    assert "new" in files.read_text(out)
    assert files.undo() and "old" in files.read_text(out), "one undo, the old copy is back at its own name"
    trashed = os.listdir(journal / "Trash")
    assert len(trashed) == 1 and "new" in files.read_text(str(journal / "Trash" / trashed[0]))
    assert not os.path.exists(journal / "m (2).xlsx")


def test_a_replace_that_cannot_land_leaves_the_old_file_in_place(journal, monkeypatch):
    src = journal / "rows.csv"
    src.write_text("a\nold\n")
    out = files.write(str(journal / "m.xlsx"), str(src))

    def refuse(a, b):
        raise OSError("disk full")
    monkeypatch.setattr(files.os, "replace", refuse)
    with pytest.raises(OSError):
        files.write(out, str(src), replace=True)
    assert "old" in files.read_text(out) and os.listdir(journal / "Trash") == []
    assert not [n for n in os.listdir(journal) if n.startswith(".")]


def test_only_text_shaped_like_a_formula_becomes_one(tmp_path):
    out = tmp_path / "s.xlsx"
    files._write_xlsx(str(out), [["a", "b", "c", "d", "e", "f"],
                                 ["=== SALE ===", "= see below", "=SUM(B1:B3)", "=A2*3", "='Call List'!A2", "'=A1"]])
    sheet = _cells(out)
    assert sheet.count("<f>") == 3 and "<f>SUM(B1:B3)</f>" in sheet and "<f>A2*3</f>" in sheet
    assert ">=== SALE ===<" in sheet and ">= see below<" in sheet and ">=A1<" in sheet


def test_a_book_that_fails_midway_leaves_no_file_behind(journal):
    # A sheet that fails after others were zipped must not leave a half-built workbook (sheets listed but missing,
    # which Excel reports as damage) as the deliverable.
    (journal / "a.csv").write_text("theme\nx\n")
    (journal / "book.json").write_text(json.dumps({"sheets": [
        {"name": "Ok", "rows": [["a"], ["1"]]},
        {"name": "Asks", "csv": "a.csv", "lists": {"theme": ["one, two"]}},
    ]}))
    with pytest.raises(SystemExit):
        files.write(str(journal / "book.xlsx"), str(journal / "book.json"))
    assert not os.path.exists(journal / "book.xlsx")
    assert [n for n in os.listdir(journal) if n.endswith(".xlsx")] == []


def test_a_date_time_keeps_its_minutes(tmp_path):
    # Serials kept to 6 significant digits would read 07:09 back as 07:12.
    out = tmp_path / "t.xlsx"
    files._write_xlsx(str(out), [["joined"], ["2030-01-17 07:09"], ["2030-01-15"]])
    xml = _cells(str(out), 1)
    assert '<v>47500.2979166667</v>' in xml and '<v>47498</v>' in xml


def test_code_files_are_not_written(tmp_path):
    src = tmp_path / "a.py"
    src.write_text("print(1)\n")
    with pytest.raises(SystemExit):
        files.write(str(tmp_path / "b.py"), str(src))
