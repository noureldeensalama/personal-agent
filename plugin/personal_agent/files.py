"""Files for the agent: find, read, organize (with undo) and write documents, in one terminal helper.

    files find QUERY [--kind pdf|doc|sheet|slides|image|code|text|folder] [--since DAYS] [--in DIR] [--limit N]
    files read PATH [--pages 1-3,5] [--max CHARS]     text out of any document (PDF, Word, PowerPoint, Excel,
                                                      rtf/doc/odt/html, images by OCR, plain text and code)
    files info PATH                                   Spotlight metadata in a few lines
    files mkdir DIR | move SRC... DEST | rename PATH NEW_NAME | trash PATH...   (journaled; trash = to the Trash)
    files undo [N]                                    undo the last N changes (default 1)
    files write OUT --from SOURCE [--replace]         md -> docx/html/pdf (pandoc, a headless browser), csv or
                                                      json -> xlsx, copies md/csv. --replace updates OUT in place
                                                      (old copy to the Trash); without it an existing OUT gets a
                                                      second file 'OUT (2)'.

A workbook in one call: files write book.xlsx --from book.json, where book.json is
    {"sheets": [{"name": "README", "header": false, "rows": [["Title"], ["Reference date", "2030-01-15"]]},
                {"name": "Items", "csv": "items.csv", "freeze": "C2"},
                {"name": "Call List", "csv": "calls.csv", "lists": {"outcome": ["no answer", "interested", "no"]}}]}
("csv" paths are relative to the JSON.) Each cell is typed: =COUNTIF(Items!$G:$G,A2) stays a live formula, 42 or 3.5
a number, 2030-01-15 a real date, https://... a clickable link, long text wraps; ids and phones (leading 0 or 12+
digits) stay text, and so does "=== SALE ==="; a leading ' keeps anything as typed text ('=A1 is the text =A1).
Table sheets get a dark header row, frozen header (or "freeze": "C2" for columns too), filters and sized columns;
"lists" makes dropdowns (column header -> values); "header": false is a notes sheet (bold first column, no filters).

Why a helper: reading a document through screenshots is slow and lossy, and guessing paths fails. Reading here is
local and fast (PDFKit, the Office XML, textutil, tesseract), finding is Spotlight (a bounded folder walk on Windows),
every change is journaled and reversible, and nothing is ever deleted or overwritten.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from xml.etree import ElementTree as ET
from .os_layer import app_support, is_windows

APP_SUPPORT = app_support()
JOURNAL = os.path.join(APP_SUPPORT, "files-journal.jsonl")
TRASH = os.path.expanduser("~/.Trash")
# A Chromium-family browser prints HTML to PDF headless; the first one installed is used.
HEADLESS_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
MAX_CHARS = 20000
# `files write` makes documents, not source code: a code file is written by the user's own tools. guard.py uses this.
CODE_EXT = frozenset((
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".dart", ".swift", ".kt", ".kts", ".java", ".go", ".rs",
    ".rb", ".php", ".c", ".cc", ".cpp", ".h", ".hpp", ".m", ".mm", ".cs", ".sh", ".zsh", ".bash", ".fish", ".html",
    ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte", ".astro", ".sql", ".lua", ".pl", ".r", ".scala",
    ".ex", ".exs", ".hs", ".clj", ".gradle", ".scpt", ".applescript", ".ps1", ".bat", ".ipynb", ".prisma",
    ".graphql", ".tf", ".nix", ".zig", ".sol", ".arb"))

KIND_TYPES = {
    "pdf": ["com.adobe.pdf"],
    "doc": ["org.openxmlformats.wordprocessingml.document", "com.microsoft.word.doc", "public.rtf",
            "org.oasis-open.opendocument.text", "com.apple.iwork.pages.sffpages"],
    "sheet": ["org.openxmlformats.spreadsheetml.sheet", "com.microsoft.excel.xls", "public.comma-separated-values-text",
              "com.apple.iwork.numbers.sffnumbers"],
    "slides": ["org.openxmlformats.presentationml.presentation", "com.microsoft.powerpoint.ppt",
               "com.apple.iwork.keynote.sffkey"],
    "image": ["public.image"],
    "code": ["public.source-code"],
    "text": ["public.text"],
    "folder": ["public.folder"],
}
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".log", ".xml",
            ".py", ".js", ".ts", ".tsx", ".jsx", ".dart", ".swift", ".kt", ".java", ".go", ".rs", ".rb", ".php",
            ".c", ".h", ".cpp", ".hpp", ".cs", ".sh", ".zsh", ".sql", ".css", ".scss", ".env", ".gitignore"}
TEXTUTIL_EXT = {".doc", ".rtf", ".rtfd", ".odt", ".html", ".htm", ".webarchive", ".wordml"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".heic", ".webp"}
_NOISE = (os.path.expanduser("~/Library/"), "/Library/", "/System/", "/private/var/db/", "/.Trash/", "/node_modules/",
          "/.git/", "/.dart_tool/", "/build/", "/Pods/")
_REFUSED = ("/System", "/usr", "/bin", "/sbin", "/Library", "/etc", "/private/etc", "/private/var/db", "/private/var/root",
            os.path.expanduser("~/Library"),
            # the agent's own install and Hermes home: it never moves, trashes or writes its own setup
            os.path.realpath(os.path.expanduser(os.environ.get("PA_HOME") or "~/.personal-agent")),
            *([os.path.realpath(os.environ["HERMES_HOME"])] if os.environ.get("HERMES_HOME") else []))


class Refused(Exception):
    pass


# ---- finding -----------------------------------------------------------------------------------------------

def _escape(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def build_query(text="", kind=None, since_days=None):
    parts = []
    text = " ".join(str(text or "").split())
    if text:
        t = _escape(text)
        names = " && ".join(f'kMDItemDisplayName == "*{_escape(word)}*"cd' for word in text.split())
        parts.append(f'(({names}) || kMDItemTextContent == "{t}"cdw)')
    if kind:
        types = [f'kMDItemContentTypeTree == "{ct}"' for ct in KIND_TYPES.get(kind, [])]
        if types:
            parts.append(types[0] if len(types) == 1 else "(" + " || ".join(types) + ")")
    if since_days:
        parts.append(f"kMDItemFSContentChangeDate >= $time.today(-{int(since_days)})")
    return " && ".join(parts)


def _mdfind(query, where=None):
    argv = ["mdfind"] + (["-onlyin", where] if where else []) + [query]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=25)
    return [line for line in out.stdout.splitlines() if line]


# Windows has no Spotlight: a bounded walk of the user's folders by name (not content), by extension for --kind.
KIND_EXT = {"pdf": {".pdf"}, "doc": {".docx", ".doc", ".rtf", ".odt", ".pages"},
            "sheet": {".xlsx", ".xls", ".csv", ".numbers"}, "slides": {".pptx", ".ppt", ".key"},
            "image": IMAGE_EXT, "code": set(CODE_EXT), "text": TEXT_EXT}
WALK_MAX_S = 8.0
WALK_MAX_HITS = 400
_WALK_SKIP = {"node_modules", "AppData", "$Recycle.Bin", "__pycache__", "venv", "build", "Pods", "Library"}


def _walk_find(text="", kind=None, since_days=None, where=None, max_s=WALK_MAX_S, max_hits=WALK_MAX_HITS,
               clock=time.monotonic):
    """Paths whose name holds every word of `text` (case ignored), of `kind`, changed in the last `since_days`: the
    likely folders first, then the rest of home; stops after max_s seconds or max_hits paths."""
    words = [w.lower() for w in str(text or "").split()]
    exts = KIND_EXT.get(kind) if kind != "folder" else None
    cutoff = time.time() - float(since_days) * 86400 if since_days else None
    home = os.path.expanduser("~")
    roots = [where] if where else [os.path.join(home, d) for d in ("Desktop", "Documents", "Downloads")] + [home]
    started, out, walked = clock(), [], set()
    for root in roots:
        if not os.path.isdir(root) or root in walked:
            continue
        walked.add(root)
        for folder, dirs, names in os.walk(root):
            if clock() - started > max_s:
                return out
            dirs[:] = [d for d in dirs if d not in _WALK_SKIP and not d.startswith(".")
                       and os.path.join(folder, d) not in walked]
            for name in (dirs if kind == "folder" else names):
                low = name.lower()
                if any(w not in low for w in words) or (exts and os.path.splitext(low)[1] not in exts):
                    continue
                path = os.path.join(folder, name)
                if cutoff:
                    try:
                        if os.stat(path).st_mtime < cutoff:
                            continue
                    except OSError:
                        continue
                out.append(path)
                if len(out) >= max_hits:
                    return out
    return out


def find(text="", kind=None, since_days=None, where=None, limit=20):
    query = build_query(text, kind, since_days)
    if not query:
        raise SystemExit("files find: give a query, a --kind or --since")
    rows = []
    found = _walk_find(text, kind, since_days, where) if is_windows() else _mdfind(query, where)
    for path in found:
        if any(noise in path + "/" for noise in _NOISE) and not (where and path.startswith(where)):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        rows.append({"path": path, "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                     "size": st.st_size, "_m": st.st_mtime})
    rows.sort(key=lambda r: r["_m"], reverse=True)
    for row in rows:
        row.pop("_m")
    return rows[: max(1, int(limit))]


# ---- reading -----------------------------------------------------------------------------------------------

def bounded(text, max_chars=MAX_CHARS):
    text = str(text or "")
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n[... {len(text) - max_chars} more characters; use --max N or --pages to see more]"


def page_numbers(spec, count):
    if not str(spec or "").strip():
        return list(range(1, count + 1))
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            out += range(int(a), int(b) + 1)
        elif part:
            out.append(int(part))
    return [n for n in dict.fromkeys(out) if 1 <= n <= count]


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _docx(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))

    def para_text(p):
        bits = []
        for node in p.iter():
            name = _local(node.tag)
            if name == "t" and node.text:
                bits.append(node.text)
            elif name == "tab":
                bits.append("\t")
            elif name in ("br", "cr"):
                bits.append("\n")
        return "".join(bits)

    body = next((el for el in root if _local(el.tag) == "body"), root)
    lines = []
    for el in body:
        name = _local(el.tag)
        if name == "p":
            lines.append(para_text(el))
        elif name == "tbl":
            for row in (r for r in el.iter() if _local(r.tag) == "tr"):
                cells = [" ".join(para_text(p) for p in c.iter() if _local(p.tag) == "p").strip()
                         for c in row if _local(c.tag) == "tc"]
                lines.append(" | ".join(cells))
    return "\n".join(lines).strip() + "\n"


def _pptx(path):
    with zipfile.ZipFile(path) as z:
        slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        out = []
        for number, name in enumerate(slides, 1):
            root = ET.fromstring(z.read(name))
            paras = []
            for p in (el for el in root.iter() if _local(el.tag) == "p"):
                text = "".join(t.text or "" for t in p.iter() if _local(t.tag) == "t").strip()
                if text:
                    paras.append(text)
            out.append(f"--- slide {number} ---\n" + "\n".join(paras))
    return "\n".join(out).strip() + "\n"


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref or "A").group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _date_styles(z, names):
    """Indexes of the cell styles that show a number as a date, so a read shows 2030-01-15, not 47498."""
    if "xl/styles.xml" not in names:
        return set()
    styles = ET.fromstring(z.read("xl/styles.xml"))
    custom = {el.get("numFmtId"): el.get("formatCode", "") for el in styles.iter() if _local(el.tag) == "numFmt"}
    xfs = next((el for el in styles if _local(el.tag) == "cellXfs"), [])
    found = set()
    for i, xf in enumerate(x for x in xfs if _local(x.tag) == "xf"):
        fid = xf.get("numFmtId", "0")
        code = re.sub(r'"[^"]*"|\[[^\]]*\]', "", custom.get(fid, ""))
        if (fid.isdigit() and 14 <= int(fid) <= 22) or re.search(r"[dy]", code, re.IGNORECASE):
            found.add(str(i))
    return found


def _serial_date(value):
    import datetime
    day = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=float(value))
    return day.strftime("%Y-%m-%d %H:%M" if day.hour or day.minute else "%Y-%m-%d")


def _xlsx(path, max_rows=300):
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")):
                shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
        dates = _date_styles(z, names)
        targets = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                targets[rel.get("Id")] = "xl/" + rel.get("Target", "").lstrip("/").replace("xl/", "", 1)
        sheets = []
        workbook = ET.fromstring(z.read("xl/workbook.xml"))
        for index, sheet in enumerate(el for el in workbook.iter() if _local(el.tag) == "sheet"):
            rid = next((v for k, v in sheet.attrib.items() if k.endswith("}id") or k == "r:id"), None)
            part = targets.get(rid) or f"xl/worksheets/sheet{sheet.get('sheetId') or index + 1}.xml"
            if part not in names:
                part = f"xl/worksheets/sheet{index + 1}.xml"
            sheets.append((sheet.get("name") or f"Sheet{index + 1}", part))
        out = []
        for title, part in sheets:
            if part not in names:
                continue
            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            rows = [r for r in ET.fromstring(z.read(part)).iter() if _local(r.tag) == "row"]
            for row in rows[:max_rows]:
                values = []
                for cell in (c for c in row if _local(c.tag) == "c"):
                    kind = cell.get("t")
                    v = next((x.text for x in cell if _local(x.tag) == "v"), None)
                    f = next((x.text for x in cell if _local(x.tag) == "f"), None)
                    if kind == "s" and v is not None:
                        value = shared[int(v)] if int(v) < len(shared) else ""
                    elif kind == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t")
                    elif v is None and f:
                        value = "=" + f           # a formula nothing has calculated yet (files write makes these)
                    elif v is not None and kind in (None, "n") and cell.get("s") in dates:
                        try:
                            value = _serial_date(v)
                        except (ValueError, OverflowError):
                            value = v
                    else:
                        value = v or ""
                    col = _col_index(cell.get("r"))
                    while len(values) < col:
                        values.append("")
                    values.append(value)
                writer.writerow(values)
            more = f"[... {len(rows) - max_rows} more rows]\n" if len(rows) > max_rows else ""
            out.append(f"=== sheet: {title} ===\n{buf.getvalue()}{more}")
    return "\n".join(out)


def _ocr(image_path):
    tesseract = shutil.which("tesseract") or "/opt/homebrew/bin/tesseract"
    if not os.path.exists(tesseract):
        return "(no OCR available: install tesseract)"
    # PA_OCR_LANGS: tesseract's own language list ("eng+deu"); English when unset.
    lang = os.environ.get("PA_OCR_LANGS") or "eng"
    out = subprocess.run([tesseract, image_path, "stdout", "-l", lang], capture_output=True, text=True, timeout=120)
    return out.stdout.strip()


def _pdf(path, pages=""):
    import Quartz
    from Foundation import NSURL

    doc = Quartz.PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(path))
    if doc is None:
        raise RuntimeError("not a readable PDF")
    count = doc.pageCount()
    out = [f"[{count} page(s)]"]
    for number in page_numbers(pages, count):
        page = doc.pageAtIndex_(number - 1)
        text = (page.string() or "").strip()
        if not text:
            text = _ocr_pdf_page(page) or "(no text on this page)"
        out.append(f"--- page {number} ---\n{text}")
    return "\n".join(out) + "\n"


def _ocr_pdf_page(page):
    try:
        import Quartz
        from AppKit import NSBitmapImageRep

        box = page.boundsForBox_(Quartz.kPDFDisplayBoxMediaBox)
        scale = 2.0
        image = page.thumbnailOfSize_forBox_((box.size.width * scale, box.size.height * scale),
                                             Quartz.kPDFDisplayBoxMediaBox)
        rep = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
        png = rep.representationUsingType_properties_(4, None)       # NSBitmapImageFileTypePNG
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "page.png")
            png.writeToFile_atomically_(target, True)
            return _ocr(target)
    except Exception as exc:
        return f"(scanned page; OCR failed: {type(exc).__name__})"


def _image(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".heic", ".webp"):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "image.png")
            subprocess.run(["sips", "-s", "format", "png", path, "--out", target], capture_output=True, timeout=60)
            return _ocr(target)
    return _ocr(path)


def read_text(path, pages=""):
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(path):
        entries = sorted(os.listdir(path))
        return f"(folder with {len(entries)} entries)\n" + "\n".join(entries[:200]) + "\n"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _pdf(path, pages)
    if ext == ".docx":
        return _docx(path)
    if ext == ".pptx":
        return _pptx(path)
    if ext in (".xlsx", ".xlsm"):
        return _xlsx(path)
    if ext in TEXTUTIL_EXT:
        out = subprocess.run(["textutil", "-convert", "txt", "-stdout", path], capture_output=True, text=True, timeout=60)
        return out.stdout
    if ext in IMAGE_EXT:
        return _image(path)
    with open(path, "rb") as handle:
        head = handle.read(4096)
    if ext in TEXT_EXT or b"\x00" not in head:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    return info(path) + "\n(binary file: no text to read)\n"


def info(path):
    keys = ["kMDItemKind", "kMDItemFSSize", "kMDItemContentCreationDate", "kMDItemContentModificationDate",
            "kMDItemLastUsedDate", "kMDItemWhereFroms", "kMDItemNumberOfPages", "kMDItemPixelWidth",
            "kMDItemPixelHeight", "kMDItemDurationSeconds", "kMDItemAuthors", "kMDItemTitle"]
    argv = ["mdls"] + [arg for key in keys for arg in ("-name", key)] + [path]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=20).stdout
    lines = [" ".join(line.split()) for line in out.splitlines() if "(null)" not in line and line.strip()]
    return f"{path}\n" + "\n".join(lines)


# ---- organizing, journaled -----------------------------------------------------------------------------------

def _guard(path):
    real = os.path.abspath(os.path.expanduser(path))
    if any(real == root or real.startswith(root + "/") for root in _REFUSED):
        raise Refused(f"refusing to touch system or library files: {real}")
    if "/.git/" in real + "/" and not real.endswith("/.git") or os.path.basename(real) == ".git":
        raise Refused(f"refusing to touch git internals: {real}")
    return real


def _unique(target):
    if not os.path.exists(target):
        return target
    base, ext = os.path.splitext(target)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def _journal(entry):
    os.makedirs(os.path.dirname(JOURNAL), exist_ok=True)
    with open(JOURNAL, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({**entry, "at": time.time()}) + "\n")


def _move(src, target, **extra):
    src = _guard(src)
    _guard(target)
    if not os.path.exists(src):
        raise FileNotFoundError(src)
    target = _unique(target)
    shutil.move(src, target)
    _journal({"op": "move", "from": src, "to": target, **extra})
    return target


def mkdir(path):
    path = _guard(path)
    if not os.path.isdir(path):
        os.makedirs(path)
        _journal({"op": "mkdir", "path": path})
    return path


def move(srcs, dest):
    dest = os.path.abspath(os.path.expanduser(dest))
    if os.path.isdir(dest):
        return [_move(src, os.path.join(dest, os.path.basename(os.path.abspath(src)))) for src in srcs]
    if len(srcs) != 1:
        raise SystemExit("files move: several sources need an existing folder as the destination")
    return [_move(srcs[0], dest)]


def rename(path, new_name):
    if "/" in new_name:
        raise SystemExit("files rename: give a name, not a path (use move for that)")
    path = os.path.abspath(os.path.expanduser(path))
    return _move(path, os.path.join(os.path.dirname(path), new_name))


def trash(paths):
    return [_move(p, os.path.join(TRASH, os.path.basename(os.path.abspath(os.path.expanduser(p)))), trash=True)
            for p in paths]


def undo(n=1):
    try:
        with open(JOURNAL, encoding="utf-8") as handle:
            entries = [json.loads(line) for line in handle if line.strip()]
    except OSError:
        return []
    done, keep = [], entries[: max(0, len(entries) - n)]
    for entry in reversed(entries[len(keep):]):
        if entry["op"] == "move" and os.path.exists(entry["to"]):
            back = _unique(entry["from"])
            os.makedirs(os.path.dirname(back), exist_ok=True)
            shutil.move(entry["to"], back)
            done.append(f"moved back {entry['to']} -> {back}")
        elif entry["op"] == "replace" and os.path.exists(entry["old"]):
            if os.path.exists(entry["path"]):
                shutil.move(entry["path"], _unique(os.path.join(TRASH, os.path.basename(entry["path"]))))
            shutil.move(entry["old"], entry["path"])
            done.append(f"put the earlier {entry['path']} back (the replacement is in the Trash)")
        elif entry["op"] == "mkdir" and os.path.isdir(entry["path"]) and not os.listdir(entry["path"]):
            os.rmdir(entry["path"])
            done.append(f"removed empty folder {entry['path']}")
    with open(JOURNAL, "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(e) + "\n" for e in keep)
    return done


# ---- writing -----------------------------------------------------------------------------------------------

def _xml_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _col_name(i):
    name = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        name = chr(65 + rem) + name
    return name


# Cell text Excel cannot hold (XML-illegal control characters, lone surrogates, U+FFFD left by a bad decode):
# one of them in a scraped name makes the whole file "need repair".
_BAD_TEXT = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffd\ufffe\uffff]")
# A number only when it is a quantity: up to 11 digits and no leading zero. Phone numbers lose their leading 0 as
# numbers, and ids of 16+ digits lose their last digits to float precision, so those stay text.
_NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,10})(?:\.\d+)?")
_DATE = re.compile(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::\d\d)?)?")
_URL = re.compile(r"(?:https?://|mailto:)\S+")
# A formula starts like one: =SUM(, =A2*3, =-1, =(B2), ='Call List'!A1. "=== SALE ===" or "= see below" is text.
_FORMULA = re.compile(r"=(?:[A-Za-z_][\w.]*[(!]|\$?[A-Za-z]{1,3}\$?\d|[-+]?[\d(]|'[^']+'!)")
HEADER_FILL = "FF1F3A5F"
# cellXfs: 0 plain, 1 header (white bold on dark blue), 2 date, 3 wrapped text, 4 link, 5 bold, 6 date and time
_STYLES = (
    '<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/><numFmt numFmtId="165" '
    'formatCode="yyyy-mm-dd hh:mm"/></numFmts>'
    '<fonts count="4"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/>'
    '<name val="Calibri"/></font><font><u/><sz val="11"/><color rgb="FF0563C1"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    f'<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    f'<fill><patternFill patternType="solid"><fgColor rgb="{HEADER_FILL}"/><bgColor indexed="64"/></patternFill></fill></fills>'
    '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="7"><xf/>'
    '<xf fontId="1" fillId="2" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
    '<xf numFmtId="164" applyNumberFormat="1"/><xf applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
    '<xf fontId="2" applyFont="1"/><xf fontId="3" applyFont="1" applyAlignment="1"><alignment vertical="top"/></xf>'
    '<xf numFmtId="165" applyNumberFormat="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>')


def _col_index_of(letters):
    return _col_index(letters + "1")


def _sheet_name(name, taken):
    name = re.sub(r"[\[\]:*?/\\]", " ", _BAD_TEXT.sub("", str(name or "Sheet"))).strip().strip("'")[:31] or "Sheet"
    base, n = name, 2
    while name.lower() in taken:
        name = f"{base[:27]} ({n})"
        n += 1
    taken.add(name.lower())
    return name


def _cell(ref, value, style=None):
    """One cell, typed: '=...' a formula, a quantity a number, YYYY-MM-DD a date, a URL a link (returned), the rest
    text; a leading apostrophe keeps it text as typed. Returns (xml, url to link or None)."""
    if value is None or value == "":
        return "", None
    s = f' s="{style}"' if style is not None else ""
    if isinstance(value, bool):
        return f'<c r="{ref}"{s} t="b"><v>{int(value)}</v></c>', None
    if isinstance(value, (int, float)) and value == value and abs(value) != float("inf"):
        return f'<c r="{ref}"{s}><v>{value!r}</v></c>', None
    text = _BAD_TEXT.sub("", str(value))[:32767]
    if style is None and text.startswith("'"):
        text = text[1:]
    elif style is None and _FORMULA.match(text):
        return f'<c r="{ref}"><f>{_xml_escape(text[1:])}</f></c>', None
    elif style is None and _NUMBER.fullmatch(text):
        return f'<c r="{ref}"><v>{text}</v></c>', None
    elif style is None and _DATE.fullmatch(text):
        import datetime
        y, mo, d, hh, mm = _DATE.fullmatch(text).groups()
        try:
            at = datetime.datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0))
        except ValueError:
            at = None
        if at:
            serial = (at - datetime.datetime(1899, 12, 30)).total_seconds() / 86400
            # every minute kept: `:g` keeps only 6 digits, so 07:09 would read back as 07:12
            value = f"{serial:.10f}".rstrip("0").rstrip(".")
            return f'<c r="{ref}" s="{6 if hh else 2}"><v>{value}</v></c>', None
    link = text if style is None and _URL.fullmatch(text) and len(text) <= 2000 else None
    if style is None:
        s = ' s="4"' if link else (' s="3"' if len(text) > 60 else "")
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{_xml_escape(text)}</t></is></c>', link


def _sheet_xml(sheet, ns, rel):
    """(worksheet xml, [(rId, url)]) for one sheet. A table sheet gets a dark header row, frozen panes (row 1, or
    `freeze` like "C2"), filters, sized columns and `lists` (column header or letter -> allowed values) as dropdowns.
    `header: false` makes a notes sheet (a README): bold first column, wrapped text, no filters."""
    rows = [list(r) if isinstance(r, (list, tuple)) else [r] for r in sheet.get("rows") or []]
    table = sheet.get("header", True) is not False
    cells, widths, links = [], {}, []
    for r, row in enumerate(rows, 1):
        parts = []
        for c, value in enumerate(row):
            ref = f"{_col_name(c)}{r}"
            text = "" if value is None else str(value)
            widths[c] = max(widths.get(c, 0), min(60, len(text) + (3 if table and r == 1 else 0)))
            style = 1 if table and r == 1 else (5 if not table and c == 0 and text else None)
            xml, link = _cell(ref, value, style)
            if link:
                links.append((ref, link))
            parts.append(xml)
        cells.append(f'<row r="{r}">{"".join(parts)}</row>')
    ncols = max((len(row) for row in rows), default=0)
    cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{max(8, widths.get(c, 0) + 2)}" customWidth="1"/>'
                   for c in range(ncols))
    views = extra = ""
    if table and len(rows) > 1:
        m = re.fullmatch(r"([A-Z]{0,3})(\d*)", str(sheet.get("freeze") or "A2").upper())
        x = _col_index_of(m.group(1)) if m and m.group(1) else 0
        y = int(m.group(2)) - 1 if m and m.group(2) else 1
        if x or y:
            split = (f' xSplit="{x}"' if x else "") + (f' ySplit="{y}"' if y else "")
            pane = "bottomRight" if x and y else ("bottomLeft" if y else "topRight")
            views = (f'<sheetViews><sheetView workbookViewId="0"><pane{split} topLeftCell="{_col_name(x)}{y + 1}" '
                     f'activePane="{pane}" state="frozen"/></sheetView></sheetViews>')
        extra = f'<autoFilter ref="A1:{_col_name(ncols - 1)}{len(rows)}"/>'
    checks = []
    header = [str(v or "").strip().lower() for v in (rows[0] if rows else [])]
    for key, allowed in (sheet.get("lists") or {}).items():
        key = str(key).strip()
        c = header.index(key.lower()) if key.lower() in header else (
            _col_index_of(key.upper()) if re.fullmatch(r"[A-Za-z]{1,3}", key) else None)
        values = ",".join(str(a).replace('"', '""') for a in allowed)
        if c is None or len(values) > 255 or any("," in str(a) for a in allowed):
            raise SystemExit(f"files write: list '{key}': no such column, or its values have commas or pass 255 chars")
        col = _col_name(c)
        checks.append(f'<dataValidation type="list" allowBlank="1" showErrorMessage="1" sqref="{col}2:{col}'
                      f'{len(rows) + 1000}"><formula1>"{_xml_escape(values)}"</formula1></dataValidation>')
    if checks:
        extra += f'<dataValidations count="{len(checks)}">{"".join(checks)}</dataValidations>'
    rels = [(f"rId{i + 1}", url) for i, (_ref, url) in enumerate(links)]
    if links:
        extra += "<hyperlinks>" + "".join(f'<hyperlink ref="{ref}" r:id="rId{i + 1}"/>'
                                          for i, (ref, _url) in enumerate(links)) + "</hyperlinks>"
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><worksheet {ns} xmlns:r="{rel}">{views}'
           f'{"<cols>" + cols + "</cols>" if cols else ""}<sheetData>{"".join(cells)}</sheetData>{extra}</worksheet>')
    return xml, rels


def _write_xlsx(out, sheets):
    """A workbook that opens ready to read. `sheets` is rows (one sheet) or [{"name", "rows", "header", "freeze",
    "lists"}]: formulas stay formulas, numbers numbers, dates dates, links clickable, long text wrapped, so a whole
    multi-sheet deliverable (README, data sheets, dropdowns, summary formulas) comes out of one call."""
    if sheets and not isinstance(sheets[0], dict):
        sheets = [{"name": "Sheet1", "rows": sheets}]
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rels_ns = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    taken = set()
    names = [_sheet_name(s.get("name") or f"Sheet{i + 1}", taken) for i, s in enumerate(sheets)]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/'
                             'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(sheets)))
                   + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels", f'{head}<Relationships {rels_ns}>'
                   f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'{head}<workbook {ns} xmlns:r="{rel}"><sheets>'
                   + "".join(f'<sheet name="{_xml_escape(name)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                             for i, name in enumerate(names))
                   + '</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'{head}<Relationships {rels_ns}>'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="{rel}/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                             for i in range(len(sheets)))
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", f'{head}<styleSheet {ns}>{_STYLES}</styleSheet>')
        for i, sheet in enumerate(sheets):
            xml, links = _sheet_xml(sheet, ns, rel)
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", xml)
            if links:
                z.writestr(f"xl/worksheets/_rels/sheet{i + 1}.xml.rels", f'{head}<Relationships {rels_ns}>' + "".join(
                    f'<Relationship Id="{rid}" Type="{rel}/hyperlink" Target="{_xml_escape(url)}" TargetMode="External"/>'
                    for rid, url in links) + "</Relationships>")


def _read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:      # -sig: a BOM is not part of the first header
        return list(csv.reader(handle))


def _book(source):
    """The sheets a source makes: a CSV is one sheet named after it; a JSON book lists them, each with "rows" or a
    "csv" path (relative to the JSON), plus its own options."""
    if not source.lower().endswith(".json"):
        return [{"name": os.path.splitext(os.path.basename(source))[0], "rows": _read_csv(source)}]
    with open(source, encoding="utf-8-sig") as handle:
        spec = json.load(handle)
    sheets = spec.get("sheets") if isinstance(spec, dict) else spec
    if not isinstance(sheets, list) or not sheets or not all(isinstance(s, dict) for s in sheets):
        raise SystemExit('files write: the JSON needs {"sheets": [{"name": "...", "csv": "file.csv"} or "rows": [[...]]}]}')
    book = []
    for sheet in sheets:
        sheet = dict(sheet)
        if sheet.get("csv"):
            sheet["rows"] = _read_csv(os.path.join(os.path.dirname(source), os.path.expanduser(sheet["csv"])))
        book.append(sheet)
    return book


def write(out, source, replace=False):
    """Make OUT from SOURCE. An existing OUT is kept and the new file gets 'OUT (2)', unless `replace`: then it is
    built beside it and the old one goes to the Trash (journaled, `files undo` brings it back), so repeated passes
    of a task update one master file instead of leaving a pile of exports."""
    final = os.path.abspath(os.path.expanduser(out))
    source = os.path.abspath(os.path.expanduser(source))
    _guard(final)
    if not replace:
        final = _unique(final)
    os.makedirs(os.path.dirname(final), exist_ok=True)
    ext, src_ext = os.path.splitext(final)[1].lower(), os.path.splitext(source)[1].lower()
    if ext == src_ext and ext in CODE_EXT:
        raise SystemExit(f"files write: {ext} is code; files write makes documents, not source code")
    # Always built beside it and moved in whole: a build that fails midway must never be left as the deliverable.
    stem = os.path.splitext(os.path.basename(final))[0]
    out = os.path.join(os.path.dirname(final), f".{stem}.part{ext}")
    old = None
    try:
        _make(out, source, ext, src_ext)
        if os.path.exists(final):
            old = _unique(os.path.join(TRASH, os.path.basename(final)))
            shutil.move(final, old)
        try:
            os.replace(out, final)
        except BaseException:
            if old:
                try:
                    shutil.move(old, final)      # the new file did not land: the old one goes back where it was
                except OSError:
                    _journal({"op": "replace", "path": final, "old": old})   # `files undo` can still bring it back
            raise
    finally:
        if os.path.exists(out):
            os.remove(out)
    # One entry, so one `files undo` puts the old copy back (and the new one in the Trash).
    _journal({"op": "replace", "path": final, "old": old} if old else {"op": "write", "path": final})
    return final


def _make(out, source, ext, src_ext):
    if ext == src_ext or (ext in (".md", ".txt", ".csv") and src_ext in (".md", ".txt", ".csv")):
        shutil.copyfile(source, out)
    elif ext == ".xlsx":
        _write_xlsx(out, _book(source))
    elif ext in (".docx", ".html", ".odt", ".rtf", ".epub"):
        pandoc = shutil.which("pandoc") or "/opt/homebrew/bin/pandoc"
        subprocess.run([pandoc, source, "-s", "-o", out], check=True, capture_output=True, timeout=120)
    elif ext == ".pdf":
        pandoc = shutil.which("pandoc") or "/opt/homebrew/bin/pandoc"
        with tempfile.TemporaryDirectory() as tmp:
            html = os.path.join(tmp, "doc.html")
            css = os.path.join(tmp, "doc.css")
            with open(css, "w") as handle:
                handle.write("body{font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:46em;margin:2em auto;"
                             "line-height:1.5;font-size:11pt}table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:4px 8px}")
            subprocess.run([pandoc, source, "-s", "--embed-resources", "--css", css, "--metadata",
                            f"pagetitle={os.path.basename(out)}", "-o", html], check=True, capture_output=True, timeout=120)
            browser = next((b for b in HEADLESS_BROWSERS if os.path.exists(b)), None)
            if not browser:
                raise SystemExit("files write: a PDF needs Chrome, Chromium, Edge or Brave installed")
            subprocess.run([browser, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                            f"--print-to-pdf={out}", "file://" + html], check=True, capture_output=True, timeout=120)
    else:
        raise SystemExit(f"files write: cannot make {ext} files (docx, html, pdf, xlsx, md, csv)")


# ---- command line ------------------------------------------------------------------------------------------

def _flags(args, spec):
    values, rest, i = dict(spec), [], 0
    while i < len(args):
        name = args[i][2:] if args[i].startswith("--") else None
        if name in spec and i + 1 < len(args):
            values[name] = args[i + 1]
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return values, rest


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    verb, rest = argv[0], argv[1:]
    try:
        if verb == "find":
            opts, words = _flags(rest, {"kind": "", "since": "", "in": "", "limit": "20"})
            rows = find(" ".join(words), opts["kind"] or None, opts["since"] or None,
                        os.path.expanduser(opts["in"]) if opts["in"] else None, int(opts["limit"]))
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        elif verb == "read" and rest:
            opts, paths = _flags(rest, {"pages": "", "max": str(MAX_CHARS)})
            for path in paths:
                print(bounded(read_text(path, opts["pages"]), int(opts["max"])))
        elif verb == "info" and rest:
            for path in rest:
                print(info(os.path.abspath(os.path.expanduser(path))))
        elif verb == "mkdir" and len(rest) == 1:
            print(mkdir(rest[0]))
        elif verb == "move" and len(rest) >= 2:
            print("\n".join(move(rest[:-1], rest[-1])))
        elif verb == "rename" and len(rest) == 2:
            print(rename(rest[0], rest[1]))
        elif verb == "trash" and rest:
            print("\n".join(f"in the Trash: {p}" for p in trash(rest)))
        elif verb == "undo":
            done = undo(int(rest[0]) if rest else 1)
            print("\n".join(done) or "nothing to undo")
        elif verb == "write":
            opts, outs = _flags([a for a in rest if a != "--replace"], {"from": ""})
            if len(outs) != 1 or not opts["from"]:
                raise SystemExit("files write: files write OUT --from SOURCE [--replace]")
            made = write(outs[0], opts["from"], replace="--replace" in rest)
            print(made)
            if made != os.path.abspath(os.path.expanduser(outs[0])):
                print("note: OUT already existed, so this is a second file; to update the one file instead, run it "
                      "again with --replace (the old copy goes to the Trash)", file=sys.stderr)
        else:
            print(__doc__.strip(), file=sys.stderr)
            return 2
    except Refused as exc:
        print(f"files {verb} refused: {exc}", file=sys.stderr)
        return 1
    except SystemExit:
        raise
    except Exception as exc:
        print(f"files {verb} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0
