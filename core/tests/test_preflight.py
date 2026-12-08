"""The "can I leave now?" checks (preflight.py) that read only local state, with every outside call faked."""
import io
import json

import preflight


def test_disk_says_how_much_is_free(tmp_path):
    name, ok, detail = preflight.disk(str(tmp_path), need_gb=0.0)
    assert name == "disk" and ok is True and detail.endswith("GB free")
    assert preflight.disk(str(tmp_path), need_gb=10 ** 9)[1] is False


def test_research_libs_names_what_is_missing():
    assert preflight.research_libs(find=lambda name: object()) == \
        ("research", True, "free web search and page reading available")
    missing = preflight.research_libs(find=lambda name: None if name == "ddgs" else object())
    assert missing[1] is False and "ddgs" in missing[2] and "trafilatura" not in missing[2].split(":")[0]


def test_quick_runs_only_local_checks(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight, "power_status", lambda: (True, 100))
    names = [row[0] for row in preflight.quick(home=str(tmp_path))]
    assert names == ["power", "disk", "launch agent", "research"]


def test_the_report_lists_what_to_fix():
    text = preflight.report([("power", True, "plugged in"), ("disk", False, "1 GB free")])
    assert text.splitlines()[0] == "1 thing(s) to fix before you leave:"
    assert "FIX  disk: 1 GB free" in text and "OK   power: plugged in" in text
    assert preflight.report([("power", True, "plugged in")]).startswith("Ready to leave.")


def test_transcribe_posts_the_clip_to_the_speech_server(tmp_path):
    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"RIFFfake")
    seen = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=0):
        seen["url"], seen["body"] = request.full_url, request.data
        return Response(json.dumps({"text": " open the calculator \n"}).encode())

    assert preflight.transcribe(str(wav), "http://127.0.0.1:47811", opener=opener) == "open the calculator"
    assert seen["url"] == "http://127.0.0.1:47811/inference" and b"RIFFfake" in seen["body"]
