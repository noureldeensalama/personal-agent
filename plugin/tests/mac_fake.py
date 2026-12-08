"""A stand-in Mac for the `mac` helper's tests: everything personal_agent/mac.py runs goes through its one seam
(`mac._run`), so nothing here touches the real screen, apps, clipboard, osascript or cua-driver."""
import json
import re


def win(app, pid, wid, title="", z=1, on=True, w=900, h=700):
    return {"app_name": app, "pid": pid, "window_id": wid, "title": title, "is_on_screen": on, "layer": 0, "z_index": z,
            "bounds": {"x": 0, "y": 0, "width": w, "height": h}}


def el(role, label="", value=None, token=None, x=10, y=10, **more):
    out = {"role": role, "label": label, "frame": {"x": x, "y": y, "w": 80, "h": 24}}
    if value is not None:
        out["value"] = value
    if token:
        out["element_token"] = token
    out.update(more)
    return out


SAFARI = win("Safari", 5, 50, "Example Corp", z=9)
NOTES = win("Notes", 7, 70, "Shopping", z=3)
NOOP = {"effect": "suspected_noop", "escalation": {"recommended": "foreground"}}


class FakeMac:
    def __init__(self, windows=None, elements=None, front=5, idle=30.0):
        self.windows = list(windows if windows is not None else [SAFARI, NOTES])
        self.elements = dict(elements or {})          # window_id -> [element]
        self.front, self.idle = front, idle
        self.driver, self.osa, self.sh = {}, {}, {}   # answers: tool / script marker / argv[0]
        self.calls, self.slept, self.spawned = [], [], []
        self.alive = {w["pid"] for w in self.windows}
        self.running = True                           # the driver daemon

    # ---- what the tests read back
    def tools(self):
        return [c[1] for c in self.calls if c[0] == "driver"]

    def scripts(self):
        return [c[1] for c in self.calls if c[0] == "osa"]

    def of(self, kind, name=None):
        return [c for c in self.calls if c[0] == kind and (name is None or c[1] == name)]

    def install(self, monkeypatch, mac):
        monkeypatch.setattr(mac, "_run", self.run)
        monkeypatch.setattr(mac, "_spawn", self.spawned.append)
        monkeypatch.setattr(mac, "_sleep", self.slept.append)
        monkeypatch.setattr(mac, "_daemon", [False])
        return self

    # ---- the seam
    def run(self, argv, input=None, timeout=10.0):
        argv = [str(a) for a in argv]
        head = argv[0]
        if head == "cua-driver":
            return self._driver(argv)
        if head == "osascript":
            return self._osa(argv)
        if head == "lsappinfo":
            return (0, "ASN:0x0-0x1:", "") if argv[1] == "front" else (0, f'"pid"={self.front}', "")
        if head == "ioreg":
            if "IOHIDSystem" not in argv:
                return 0, "", ""                      # the lock-state query: never locked here
            value = self.idle() if callable(self.idle) else self.idle
            return 0, ("" if value is None else f'"HIDIdleTime" = {int(value * 1e9)}'), ""
        if head == "ps":
            return (0 if int(argv[-1]) in self.alive else 1), "", ""
        self.calls.append(("sh", argv, input))
        answer = self.sh.get(head, (0, "", ""))
        return answer(argv, input) if callable(answer) else answer

    def _driver(self, argv):
        if argv[1] == "status":
            self.calls.append(("status",))
            return 0, ("cua-driver daemon is running" if self.running else "not running"), ""
        tool, args = argv[2], json.loads(argv[3])
        self.calls.append(("driver", tool, args))
        if tool in self.driver:
            answer = self.driver[tool]
            answer = answer(args) if callable(answer) else answer
            if answer == "TIMEOUT":
                return 124, "", "timed out"
            if isinstance(answer, Exception):
                return 1, "", str(answer)
            if answer is not None:
                if args.get("delivery_mode") == "foreground":
                    self.front = args["pid"]
                return 0, json.dumps(answer), ""
        if args.get("delivery_mode") == "foreground":
            self.front = args["pid"]                  # the driver raises the window it acts in
        if tool == "list_windows":
            return 0, json.dumps({"windows": self.windows}), ""
        if tool == "get_window_state":
            return 0, json.dumps({"elements": self.elements.get(args["window_id"], []), "snapshot_id": "s1",
                                  "screenshot_scale": 2.0,
                                  "window_bounds": {"x": 0, "y": 0, "width": 900, "height": 700}}), ""
        if tool == "bring_to_front":
            self.front = args["pid"]
        if tool == "set_value":
            for items in self.elements.values():
                for item in items:
                    if item.get("element_token") == args.get("element_token"):
                        item["value"] = args["value"]
        return 0, "{}", ""

    def _osa(self, argv):
        at = argv.index("-e")
        script, args = argv[at + 1], argv[at + 3:]      # argv[at + 2] is the helper's own leading word
        found = re.search(r"pa:(\w+)", script)
        marker = found.group(1) if found else "?"
        self.calls.append(("osa", marker, args))
        answer = self.osa.get(marker)
        answer = answer(args) if callable(answer) else answer
        if isinstance(answer, Exception):
            return 1, "", str(answer)
        if answer is None:
            answer = self._osa_default(marker, args)
        return 0, answer if isinstance(answer, str) else json.dumps(answer), ""

    def _osa_default(self, marker, args):
        if marker == "procs":
            seen, out = set(), []
            for w in self.windows:
                if w["pid"] not in seen:
                    seen.add(w["pid"])
                    out.append({"pid": w["pid"], "name": w["app_name"], "shown": w["app_name"],
                                "front": w["pid"] == self.front, "visible": True})
            return out
        if marker == "quit":
            self.alive.discard(int(args[0]))
        return ""
