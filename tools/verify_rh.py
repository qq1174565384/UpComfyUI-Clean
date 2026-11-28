"""Verify imported RunningHub workflows against the local API JSONs."""
import json
import os
import sys
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPORT = os.path.join(BASE, "cloud_export")
URL = "https://www.runninghub.cn/api/openapi/getJsonApiFormat"
KEY = os.environ.get("RH_API_KEY", "")

pairs = [
    ("standard", os.path.join(EXPORT, "video", "video_standard_h3.json")),
    ("ultrafast4v80", os.path.join(EXPORT, "video", "video_ultrafast4v80.json")),
    ("pika_ref2va", os.path.join(EXPORT, "video", "video_pika_ref2va.json")),
    ("pika_user_mp", os.path.join(EXPORT, "video", "video_pika_user_mp.json")),
    ("pika_taomate", os.path.join(EXPORT, "video", "video_pika_taomate_720p.json")),
    ("rtx_sr", os.path.join(EXPORT, "upscale", "upscale_rtx_sr.json")),
    ("rtx_interp", os.path.join(EXPORT, "upscale", "upscale_rtx_interp.json")),
    ("rtx_sr_interp", os.path.join(EXPORT, "upscale", "upscale_rtx_sr_interp.json")),
    ("seedvr2", os.path.join(EXPORT, "upscale", "upscale_seedvr2.json")),
    ("relayvsr", os.path.join(EXPORT, "upscale", "upscale_relayvsr.json")),
]


def post(workflow_id):
    body = json.dumps({"apiKey": KEY, "workflowId": str(workflow_id)}).encode()
    req = urllib.request.Request(
        URL,
        data=body,
        headers={
            "Authorization": "Bearer " + KEY,
            "Content-Type": "application/json",
            "Host": "www.runninghub.cn",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def compare(orig, rh):
    out = {"orig_nodes": len(orig), "rh_nodes": len(rh), "missing": [], "extra": [], "class_diff": [], "input_diff": []}
    for nid in orig:
        if nid not in rh:
            out["missing"].append((nid, orig[nid].get("class_type")))
    for nid in rh:
        if nid not in orig:
            out["extra"].append((nid, rh[nid].get("class_type")))
    for nid in set(orig) & set(rh):
        a, b = orig[nid], rh[nid]
        if a.get("class_type") != b.get("class_type"):
            out["class_diff"].append((nid, a.get("class_type"), b.get("class_type")))
            continue
        ai, bi = a.get("inputs") or {}, b.get("inputs") or {}
        for k in set(ai) | set(bi):
            va, vb = ai.get(k, "<absent>"), bi.get(k, "<absent>")
            if isinstance(va, list) and isinstance(vb, list):
                same = [str(x) for x in va] == [str(x) for x in vb]
            else:
                same = va == vb
            if not same:
                out["input_diff"].append((nid, a.get("class_type"), k, va, vb))
    return out


def main():
    if not KEY:
        print("RH_API_KEY missing")
        return 2
    ids = json.load(open(os.path.join(EXPORT, "imported_ids.json"), encoding="utf-8"))
    for key, path in pairs:
        group = "video" if key in ids["video"] else "upscale"
        wf = ids[group][key]["workflow_id"]
        orig = json.load(open(path, encoding="utf-8"))
        try:
            res = post(wf)
        except Exception as e:
            print(f"FAIL {key} {wf}: request error {e}")
            continue
        if res.get("code") != 0:
            print(f"FAIL {key} {wf}: code={res.get('code')} msg={res.get('msg')}")
            continue
        prompt = res["data"].get("prompt")
        rh = json.loads(prompt) if isinstance(prompt, str) else prompt
        d = compare(orig, rh)
        verdict = "OK" if not (d["missing"] or d["extra"] or d["class_diff"]) else "MISMATCH"
        print(f"{verdict} {key} {wf} nodes {d['orig_nodes']}->{d['rh_nodes']} "
              f"missing={len(d['missing'])} extra={len(d['extra'])} class_diff={len(d['class_diff'])} input_diff={len(d['input_diff'])}")
        for label in ("missing", "extra", "class_diff"):
            for item in d[label][:5]:
                print("   ", label, item)
        for item in d["input_diff"][:8]:
            print("    input_diff", json.dumps(item, ensure_ascii=False)[:220])
    return 0


if __name__ == "__main__":
    sys.exit(main())
