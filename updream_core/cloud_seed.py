"""RunningHub Key 就绪后自动补齐内置云端工作流与端口。

干净包不再携带个人配置，但云端工作流（含工作流 ID 与节点映射）属于程序资产，
放在 data/templates/builtin_cloud.json。首次检测到 RunningHub Key 时自动合并：
只补缺失项，不覆盖用户改过的同名工作流、端口或超分配置。
"""

import copy
import json
import os

from . import paths, schema, secrets

SEED_VERSION = 1
SEED_FILE = os.path.join(paths.TEMPLATES_DIR, "builtin_cloud.json")


def _load_seed():
    try:
        with open(SEED_FILE, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _seed_state(data, version):
    settings = data.get("settings") or {}
    if int(settings.get("cloud_builtins_version") or 0) >= version:
        return "done"
    if not secrets.resolve_runninghub_key(data.get("base") or {})[0]:
        return "no_key"
    return "ready"


def ensure_builtins(store):
    """按需合并内置云端资产，返回本次新增内容。"""
    seed = _load_seed()
    if not seed.get("workflows"):
        return {"ok": False, "reason": "builtin_seed_missing",
                "added_workflows": [], "added_ports": []}

    version = int(seed.get("version") or SEED_VERSION)
    try:
        state = _seed_state(store.read(), version)
    except Exception:
        state = "ready"
    if state == "done":
        return {"ok": True, "skipped": True, "reason": "already_seeded",
                "added_workflows": [], "added_ports": []}
    if state == "no_key":
        return {"ok": True, "skipped": True, "reason": "runninghub_key_missing",
                "added_workflows": [], "added_ports": []}

    result = {"ok": True, "skipped": False, "added_workflows": [],
              "added_ports": [], "settings_updated": False, "reason": ""}

    def mutator(data):
        if _seed_state(data, version) != "ready":
            result["skipped"] = True
            result["reason"] = "already_seeded_or_no_key"
            return result

        workflows = data.setdefault("workflows", [])
        existing_wf = {str(wf.get("id") or "") for wf in workflows}
        now = schema.now_iso()
        for item in seed.get("workflows") or []:
            wid = str(item.get("id") or "")
            if not wid or wid in existing_wf:
                continue
            row = copy.deepcopy(item)
            row.setdefault("created_at", now)
            row.setdefault("updated_at", now)
            workflows.append(row)
            existing_wf.add(wid)
            result["added_workflows"].append(wid)

        ports = data.setdefault("ports", [])
        existing_ports = {str(port.get("id") or "") for port in ports}
        for item in seed.get("ports") or []:
            pid = str(item.get("id") or "")
            if not pid or pid in existing_ports:
                continue
            # 端口号已被用户占用时不覆盖，保留对方配置
            row = copy.deepcopy(item)
            row.setdefault("created_at", now)
            row.setdefault("updated_at", now)
            ports.append(row)
            existing_ports.add(pid)
            result["added_ports"].append(pid)

        settings = data.setdefault("settings", {})
        cloud = seed.get("cloud_upscale") or {}
        if cloud:
            target = settings.get("cloud_upscale")
            if not isinstance(target, dict):
                target = {}
                settings["cloud_upscale"] = target
            for key, value in cloud.items():
                if key == "workflow_ids":
                    ids = target.get("workflow_ids")
                    if not isinstance(ids, dict):
                        ids = {}
                        target["workflow_ids"] = ids
                    for name, wf_id in (value or {}).items():
                        if wf_id and not str(ids.get(name) or "").strip():
                            ids[name] = wf_id
                            result["settings_updated"] = True
                elif key not in target:
                    target[key] = copy.deepcopy(value)
                    result["settings_updated"] = True

        settings["cloud_builtins_version"] = version
        schema.ensure_v2_sections(data)
        result["ok"] = True
        return result

    return store.mutate(mutator)
