import json
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8010/api/v2"
ROOT = Path(__file__).resolve().parents[1]


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


targets = {
    "8004": ["32", "24", "16"],
    "8034": ["24", "16"],
    "8012": ["15", "6"],
    "8026": ["8", "18"],
    "8028": ["2", "8", "11"],
    "8032": ["5481", "5479", "5471"],
    "8036": ["115", "132", "138"],
    "8038": ["5707", "5709", "5708"],
}

for pid, nodes in targets.items():
    cat = get("/mapping/catalog?port=" + pid)
    wf = cat.get("workflow") or {}
    path = ROOT / wf.get("workflow_file", "")
    print("\n== %s %s" % (pid, wf.get("name")))
    if not path.exists():
        print("   missing template", path)
        continue
    data = json.loads(path.read_text(encoding="utf-8"))
    for nid in nodes:
        node = data.get(nid)
        if not node:
            print("   #%s <missing>" % nid)
            continue
        inputs = node.get("inputs") or {}
        brief = {}
        for key, value in inputs.items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                brief[key] = "<link:%s>" % value[0]
            else:
                text = str(value)
                brief[key] = text[:60]
        print("   #%s %s %s" % (nid, node.get("class_type"), brief))
