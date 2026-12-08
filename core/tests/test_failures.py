"""The failure ledger (failures.py): one line per thing that went wrong, whether the core fixed it itself, and the
counts the app's Settings shows ("self-healed 12, needs you 1")."""
import json
import os

import failures

NOW = 1_800_000_000.0


def rows(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def test_a_record_is_one_json_line_with_every_field(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    failures.record("sidecar", "wedged", "no answer to a ping for 70 s", recovered=True, how="restarted it",
                    at=NOW, path=path)
    [row] = rows(path)
    assert row == {"at": NOW, "area": "sidecar", "kind": "wedged", "detail": "no answer to a ping for 70 s",
                   "recovered": True, "how": "restarted it"}


def test_records_append_and_never_raise_on_a_bad_folder(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    failures.record("disk", "low", "1.2 GB free", at=NOW, path=path)
    failures.record("disk", "low", "0.9 GB free", at=NOW + 1, path=path)
    assert [r["detail"] for r in rows(path)] == ["1.2 GB free", "0.9 GB free"]
    blocked = tmp_path / "file"
    blocked.write_text("x")
    assert failures.record("disk", "low", "x", path=str(blocked / "failures.jsonl")) is None   # no exception


def test_long_details_are_cut_and_newlines_flattened(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    failures.record("core", "crash", "a\nb" + "x" * 1000, at=NOW, path=path)
    [row] = rows(path)
    assert "\n" not in row["detail"] and len(row["detail"]) <= failures.DETAIL_MAX


def test_the_ledger_rolls_over_instead_of_growing_for_ever(tmp_path, monkeypatch):
    path = str(tmp_path / "failures.jsonl")
    monkeypatch.setattr(failures, "MAX_BYTES", 400)
    for i in range(20):
        failures.record("disk", "low", f"row {i}", at=NOW + i, path=path)
    assert os.path.getsize(path) <= 400 + 200
    assert os.path.exists(path + ".1")
    every = failures.read(path=path)
    assert every[-1]["detail"] == "row 19"              # the newest is never lost
    assert [r["at"] for r in every] == sorted(r["at"] for r in every)


def test_bad_lines_are_skipped_when_read(tmp_path):
    path = tmp_path / "failures.jsonl"
    path.write_text('{"at": 1, "area": "disk", "kind": "low"}\nnot json\n[1]\n')
    assert [r["area"] for r in failures.read(path=str(path))] == ["disk"]


def test_summary_counts_the_last_day_by_area_and_names_what_needs_the_user(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    failures.record("sidecar", "wedged", "ping", recovered=True, how="restarted", at=NOW - 3 * 86400, path=path)
    failures.record("sidecar", "wedged", "ping", recovered=True, how="restarted", at=NOW - 3600, path=path)
    failures.record("whisper", "memory", "swap 7 GB", recovered=True, how="unloaded", at=NOW - 1800, path=path)
    failures.record("model", "key", "the provider refused the API key", recovered=False, at=NOW - 600, path=path)
    out = failures.summary(now=NOW, path=path)
    assert out["healed"] == 2 and out["needs_you"] == 1
    assert out["by_area"]["sidecar"] == {"healed": 1, "open": 0}
    assert out["by_area"]["model"] == {"healed": 0, "open": 1}
    assert out["open"][0]["area"] == "model" and out["open"][0]["detail"] == "the provider refused the API key"
    assert out["window_s"] == 86400


def test_a_later_recovery_closes_an_open_failure(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    failures.record("model", "key", "key refused", at=NOW - 600, path=path)
    failures.record("model", "key", "answering again", recovered=True, how="a new key was set", at=NOW - 60, path=path)
    out = failures.summary(now=NOW, path=path)
    assert out["needs_you"] == 0 and out["open"] == []
    assert out["by_area"]["model"] == {"healed": 1, "open": 0}


def test_the_same_open_failure_counts_once(tmp_path):
    path = str(tmp_path / "failures.jsonl")
    for i in range(5):
        failures.record("disk", "low", f"{1.5 - i * 0.1:.1f} GB free", at=NOW - 500 + i, path=path)
    out = failures.summary(now=NOW, path=path)
    assert out["needs_you"] == 1 and len(out["open"]) == 1 and out["open"][0]["detail"] == "1.1 GB free"
    assert out["open"][0]["count"] == 5


def test_an_empty_ledger_has_the_full_shape(tmp_path):
    out = failures.summary(now=NOW, path=str(tmp_path / "none.jsonl"))
    assert out == {"window_s": 86400, "healed": 0, "needs_you": 0, "by_area": {}, "open": [], "last": None}


def test_the_command_line_writes_a_row_for_shell_scripts(tmp_path):
    path = tmp_path / "failures.jsonl"
    code = failures._main(["record", "deploy", "busy", "deployed during a long task", "--how", "waited 5 min",
                           "--path", str(path)])
    assert code == 0
    [row] = rows(path)
    assert row["area"] == "deploy" and row["kind"] == "busy" and row["recovered"] is False
    assert row["how"] == "waited 5 min"


def test_the_default_ledger_lives_in_app_support(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    assert failures.default_path() == os.path.join(str(tmp_path), "state", "failures.jsonl")
