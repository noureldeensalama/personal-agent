import pytest

import contract as c


def test_validate_accepts_a_read_op_without_action_id():
    assert c.validate({"type": "node.call", "id": "r1", "op": "see", "args": {}}) is None


@pytest.mark.parametrize("frame,needle", [
    ({"id": "r1", "op": "nope", "args": {}}, "unknown op"),
    ({"id": "r1", "op": "type", "args": {}, "action_id": "a"}, "text"),
    ({"id": "r1", "op": "files_read", "args": {}}, "path"),
    ({"id": "r1", "op": "see", "args": []}, "args"),
    ({"id": "r1", "op": "click", "args": {"target": {"name": "OK"}}}, "action_id"),
    ({"op": "see", "args": {}}, "id"),
])
def test_validate_rejects(frame, needle):
    problem = c.validate(frame)
    assert problem and needle in problem


def test_result_shapes():
    assert c.ok("r1", {"x": 1}, 12) == {"type": "node.result", "id": "r1", "ok": True, "result": {"x": 1}, "ms": 12}
    bad = c.fail("r1", "timeout", "too slow", 8000)
    assert bad["ok"] is False and bad["error"] == {"code": "timeout", "message": "too slow"}
    with pytest.raises(ValueError):
        c.fail("r1", "weird", "x")


def test_call_builder_adds_action_id_and_approval_only_for_world_changing_ops():
    read = c.call("see", {}, "r1", approval="ap-1")
    assert "action_id" not in read and "approval" not in read
    world = c.call("click", {"target": {"x": 1, "y": 2}}, "r2", approval="ap-1")
    assert world["action_id"] and world["approval"] == "ap-1"


def test_world_changing_calls_need_an_approval_marker():
    assert c.approved({"op": "see"})
    assert not c.approved({"op": "click", "action_id": "a"})
    assert not c.approved({"op": "click", "action_id": "a", "approval": "  "})
    assert not c.approved({"op": "click", "action_id": "a", "approval": True})
    assert c.approved({"op": "click", "action_id": "a", "approval": "ap-1"})


def test_action_cache_repeats_and_forgets_the_oldest():
    cache = c.ActionCache(limit=2)
    cache.put("a", {"ok": True})
    cache.put("b", {"ok": True})
    assert cache.get("a") == {"ok": True}
    cache.put("c", {"ok": True})
    assert cache.get("a") is None or cache.get("b") is None
    assert len(cache) == 2


def test_every_op_has_a_timeout():
    assert set(c.TIMEOUTS) == set(c.OPS)
