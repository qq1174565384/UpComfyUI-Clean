"""Convert ComfyUI API-format workflow JSON to UI-format JSON using the running
ComfyUI frontend (headless Edge + CDP). Also round-trips graph -> API JSON to
verify the conversion against the original input.

Usage:
  python api2ui.py <out_dir> <file1.json> [file2.json ...]
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import websocket

COMFY_URL = "http://127.0.0.1:8188/"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CDP_PORT = 9333


def wait_http(url, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def launch_browser():
    profile = os.path.join(tempfile.gettempdir(), "comfy_api2ui_profile")
    proc = subprocess.Popen(
        [
            EDGE,
            "--headless=new",
            f"--remote-debugging-port={CDP_PORT}",
            f"--user-data-dir={profile}",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-features=Translate",
            COMFY_URL,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc


def get_page_ws():
    end = time.time() + 60
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2) as r:
                targets = json.loads(r.read().decode("utf-8", "ignore"))
            for t in targets:
                if t.get("type") == "page" and "8188" in (t.get("url") or ""):
                    return t["webSocketDebuggerUrl"]
            for t in targets:
                if t.get("type") == "page":
                    return t["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.5)
    return None


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(
            ws_url, timeout=300, suppress_origin=True, max_size=200 * 1024 * 1024
        )
        self.mid = 0

    def call(self, method, params=None, timeout=300):
        self.mid += 1
        mid = self.mid
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        self.ws.settimeout(timeout)
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def evaluate(self, expr, timeout=300):
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expr,
                "awaitPromise": True,
                "returnByValue": True,
                "userGesture": True,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(json.dumps(res["exceptionDetails"])[:2000])
        return res.get("result", {}).get("value")


JS_TEMPLATE = r"""
(async () => {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (window.app && window.app.graph && window.app.graph._nodes) break;
    await new Promise(r => setTimeout(r, 200));
  }
  if (!window.app || !window.app.graph) return {error: 'app not ready'};
  const api = __API__;
  let loader = 'loadGraphData';
  let loadError = null;
  try {
    if (typeof app.loadApiJsonNow === 'function') {
      loader = 'loadApiJsonNow';
      await app.loadApiJsonNow(api);
    } else if (typeof app.loadGraphData === 'function') {
      await app.loadGraphData(api);
    } else {
      return {error: 'no loader available'};
    }
  } catch (e) {
    // The new frontend throws after the graph is already built when there is
    // no workflow entry in its store (headless, nothing saved). Keep going and
    // verify by node count below.
    loadError = String(e && (e.stack || e.message) || e).slice(0, 600);
  }
  await new Promise(r => setTimeout(r, 1200));
  if (!app.graph._nodes || app.graph._nodes.length === 0) {
    return {error: 'graph empty after load: ' + loadError, loader: loader};
  }
  const nodeIds = Object.keys(api);
  const missing = nodeIds.filter(id => !app.graph.getNodeById(Number(id)));
  let roundtrip = null, rtError = null;
  try { roundtrip = (await app.graphToPrompt()).output; }
  catch (e) { rtError = String(e && (e.stack || e.message) || e); }
  let ui = null;
  try { ui = app.graph.serialize(); } catch (e) { ui = {__error: String(e)}; }
  return {
    ok: true, loader: loader, loadError: loadError,
    nodeCount: app.graph._nodes.length,
    missing: missing,
    roundtrip: roundtrip, roundtripError: rtError, ui: ui
  };
})()
"""


def norm(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    return v


def compare(orig, rt):
    diffs = []
    ok_o = set(orig.keys())
    ok_r = set(rt.keys())
    if ok_o != ok_r:
        diffs.append({"node": "*", "issue": "node set differ", "orig_only": sorted(ok_o - ok_r), "rt_only": sorted(ok_r - ok_o)})
    for nid in sorted(ok_o & ok_r):
        a, b = orig[nid], rt[nid]
        if a.get("class_type") != b.get("class_type"):
            diffs.append({"node": nid, "issue": "class_type", "orig": a.get("class_type"), "rt": b.get("class_type")})
            continue
        ai, bi = a.get("inputs", {}), b.get("inputs", {})
        for k in sorted(set(ai) | set(bi)):
            if k not in ai:
                diffs.append({"node": nid, "issue": "extra input", "key": k, "rt": bi[k]})
            elif k not in bi:
                diffs.append({"node": nid, "issue": "missing input", "key": k, "orig": ai[k]})
            else:
                va, vb = ai[k], bi[k]
                if isinstance(va, list) and isinstance(vb, list):
                    if [str(x) for x in va] != [str(x) for x in vb]:
                        diffs.append({"node": nid, "issue": "link", "key": k, "orig": va, "rt": vb})
                else:
                    if norm(va) != norm(vb):
                        diffs.append({"node": nid, "issue": "value", "key": k, "orig": va, "rt": vb})
    return diffs


def main():
    if len(sys.argv) < 3:
        print("usage: api2ui.py <out_dir> <files...>")
        return 2
    out_dir = sys.argv[1]
    files = sys.argv[2:]
    os.makedirs(out_dir, exist_ok=True)

    if not wait_http(COMFY_URL, 30):
        print("ERROR: ComfyUI not reachable at " + COMFY_URL)
        return 1

    proc = launch_browser()
    try:
        ws_url = get_page_ws()
        if not ws_url:
            print("ERROR: cannot find CDP page target")
            return 1
        cdp = CDP(ws_url)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        try:
            cdp.call("Page.navigate", {"url": COMFY_URL})
        except Exception:
            pass

        # wait until the ComfyUI app object is alive (retry across navigations)
        info = None
        end = time.time() + 120
        while time.time() < end:
            try:
                info = cdp.evaluate(
                    "(() => ({href: location.href, ready: document.readyState, "
                    "hasApp: !!window.app, hasLoadApiJson: !!(window.app && typeof app.loadApiJson === 'function'), "
                    "hasGraphToPrompt: !!(window.app && typeof app.graphToPrompt === 'function')}))()",
                    timeout=30,
                )
                if info and info.get("hasApp"):
                    break
            except Exception:
                pass
            time.sleep(1)
        print("PROBE", json.dumps(info, ensure_ascii=False))
        if not info or not info.get("hasApp"):
            print("ERROR: ComfyUI app object never appeared")
            return 1

        for path in files:
            name = os.path.splitext(os.path.basename(path))[0]
            with open(path, "r", encoding="utf-8") as f:
                api = json.load(f)
            expr = JS_TEMPLATE.replace("__API__", json.dumps(api))
            t0 = time.time()
            res = cdp.evaluate(expr, timeout=300)
            cost = round(time.time() - t0, 1)
            if not res or not res.get("ok"):
                print(f"FAIL {name} ({cost}s): {json.dumps(res, ensure_ascii=False)[:800]}")
                continue
            diffs = compare(api, res.get("roundtrip") or {})
            out_path = os.path.join(out_dir, name + "_ui.json")
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(res["ui"], f, ensure_ascii=False)
            print(
                f"OK {name} ({cost}s) loader={res.get('loader')} nodes={res.get('nodeCount')} "
                f"missing={res.get('missing')} rtError={res.get('roundtripError')} "
                f"diffs={len(diffs)} -> {out_path}"
            )
            for d in diffs[:10]:
                print("   DIFF", json.dumps(d, ensure_ascii=False)[:300])
        return 0
    finally:
        try:
            proc.terminate()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
