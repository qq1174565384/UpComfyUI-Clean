"""Try loading an API-format workflow through different frontend entry points."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api2ui

api_path = sys.argv[1]

with open(api_path, "r", encoding="utf-8") as f:
    api = json.load(f)

JS = """
(async () => {
  const api = __API__;
  const out = {};
  try { await app.loadApiJsonNow(api); out.loadApiJsonNow = 'ok'; }
  catch (e) { out.loadApiJsonNow = String(e && (e.stack || e.message) || e).slice(0, 600); }
  await new Promise(r => setTimeout(r, 1000));
  out.nodes1 = app.graph._nodes.map(n => n.type);
  if (!out.nodes1.length) {
    try { await app.loadGraphData(api); out.loadGraphData = 'ok'; }
    catch (e) { out.loadGraphData = String(e && (e.stack || e.message) || e).slice(0, 600); }
    await new Promise(r => setTimeout(r, 1500));
    out.nodes2 = app.graph._nodes.map(n => n.type);
  }
  return out;
})()
"""

proc = api2ui.launch_browser()
try:
    ws_url = api2ui.get_page_ws()
    cdp = api2ui.CDP(ws_url)
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    end = time.time() + 90
    while time.time() < end:
        try:
            if cdp.evaluate("!!(window.app && window.app.graph)", timeout=20):
                break
        except Exception:
            pass
        time.sleep(1)
    res = cdp.evaluate(JS.replace("__API__", json.dumps(api)), timeout=180)
    print(json.dumps(res, ensure_ascii=False, indent=1)[:6000])
finally:
    try:
        proc.terminate()
    except Exception:
        pass
