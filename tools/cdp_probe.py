"""Quick CDP probe against the running ComfyUI frontend. Usage: cdp_probe.py "<js expr>" """
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api2ui


def main():
    expr = sys.argv[1]
    proc = api2ui.launch_browser()
    try:
        ws_url = api2ui.get_page_ws()
        cdp = api2ui.CDP(ws_url)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        try:
            cdp.call("Page.navigate", {"url": api2ui.COMFY_URL})
        except Exception:
            pass
        end = time.time() + 90
        while time.time() < end:
            try:
                if cdp.evaluate("!!(window.app && window.app.graph)", timeout=20):
                    break
            except Exception:
                pass
            time.sleep(1)
        val = cdp.evaluate(expr, timeout=120)
        print(json.dumps(val, ensure_ascii=False, indent=1)[:8000])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass


if __name__ == "__main__":
    main()
