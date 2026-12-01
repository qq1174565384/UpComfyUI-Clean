import json
import urllib.request

BASE = "http://127.0.0.1:8010/api/v2"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


ports = get("/ports")["ports"]
print("ports:", len(ports))
for port in ports:
    pid = str(port["id"])
    cat = get("/mapping/catalog?port=" + pid)
    m = cat.get("mapping") or {}
    wf = cat.get("workflow") or {}
    print("\n== %s %s | mode=%s | type=%s" % (pid, port.get("label"), cat.get("mode"), port.get("type")))
    keys = ["duration_node", "duration_field", "duration_unit", "fps",
            "resolution_node", "resolution_field", "resolution_ratio_field",
            "default_resolution", "ratio_labels", "megapixels_node",
            "megapixels_field", "dimension_node", "prompt_node", "save_node"]
    print("   mapping:", {k: m.get(k) for k in keys if m.get(k) not in (None, "", [])})
    print("   transforms:", (port.get("mapping") or {}).get("transforms"))
    print("   wf:", wf.get("id"), "| file:", wf.get("workflow_file"), "| backend:", wf.get("backend"))
