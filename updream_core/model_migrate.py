"""旧 ComfyUI 模型迁移：扫描、目录联接/复制、manifest 与回滚。

约定：
- 只改新 ComfyUI 的 models 目录，绝不写旧目录；
- 目标已存在且非空时先改名备份，再创建联接/复制；
- 每批操作写入 data/migration_manifest.json，可按批回滚。
"""

import json
import os
import shutil
import subprocess
import time
import uuid

from . import paths, schema


def _manifest_path():
    return paths.MIGRATION_MANIFEST


def _load_manifest():
    try:
        with open(_manifest_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        data = {}
    if isinstance(data, list):
        data = {"batches": data}
    data.setdefault("batches", [])
    return data


def _save_manifest(data):
    paths.ensure_data_dirs()
    tmp = _manifest_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _manifest_path())


def _models_dir(root):
    """兼容两种写法：直接指向 ComfyUI 目录，或指向 ComfyUI_windows_portable 便携包目录。"""
    root = os.path.abspath(root or "")
    direct = os.path.join(root, "models")
    if os.path.isdir(direct):
        return direct
    nested = os.path.join(root, "ComfyUI", "models")
    if os.path.isdir(nested):
        return nested
    return direct


def scan(root, max_files=8000):
    """扫描 ComfyUI models 目录，按子目录汇总文件数与体积。"""
    root = os.path.abspath(root or "")
    if not root or not os.path.isdir(root):
        return {"ok": False, "error": "目录不存在：%s" % (root or "未填写"), "categories": []}
    models = _models_dir(root)
    if not os.path.isdir(models):
        return {"ok": False,
                "error": "%s 下没有 models 目录（应指向 ComfyUI 目录或其便携包目录）" % root,
                "categories": []}
    categories = []
    for name in sorted(os.listdir(models)):
        folder = os.path.join(models, name)
        if not os.path.isdir(folder):
            continue
        files, size, samples = 0, 0, []
        for base, _dirs, names in os.walk(folder):
            for fname in names:
                path = os.path.join(base, fname)
                try:
                    size += os.path.getsize(path)
                except OSError:
                    pass
                if files < max_files:
                    files += 1
                    if len(samples) < 5:
                        samples.append(os.path.relpath(path, folder).replace("\\", "/"))
            if files >= max_files:
                break
        categories.append({
            "category": name,
            "path": folder,
            "files": files,
            "bytes": size,
            "samples": samples,
        })
    return {
        "ok": True,
        "root": root,
        "categories": categories,
        "total_files": sum(item["files"] for item in categories),
        "total_bytes": sum(item["bytes"] for item in categories),
    }


def _is_nonempty(path):
    try:
        return os.path.isdir(path) and bool(os.listdir(path))
    except OSError:
        return False


def build_plan(old_root, new_root, categories=None):
    if not old_root or not new_root:
        return {"ok": False, "error": "旧/新 ComfyUI 目录都要填写", "entries": []}
    old_abs, new_abs = os.path.abspath(old_root), os.path.abspath(new_root)
    if old_abs == new_abs:
        return {"ok": False, "error": "新旧目录相同，不需要迁移", "entries": []}
    old_scan = scan(old_abs)
    if not old_scan.get("ok"):
        return {"ok": False, "error": old_scan.get("error"), "entries": []}
    new_scan = scan(new_abs)
    new_categories = {item["category"]: item
                      for item in (new_scan.get("categories") or [])}
    wanted = categories or [item["category"] for item in old_scan["categories"]]
    entries = []
    for item in old_scan["categories"]:
        if item["category"] not in wanted:
            continue
        target = os.path.join(_models_dir(new_abs), item["category"])
        exists = _is_nonempty(target)
        entries.append({
            "category": item["category"],
            "source": item["path"],
            "target": target,
            "files": item["files"],
            "bytes": item["bytes"],
            "samples": item["samples"],
            "target_exists": exists,
            "target_files": (new_categories.get(item["category"]) or {}).get("files", 0),
        })
    return {"ok": True, "old_root": old_abs, "new_root": new_abs,
            "new_models_exists": new_scan.get("ok", False), "entries": entries}


def _make_junction(target, source):
    # 必须带 /c，否则 cmd 会进入交互模式而不执行 mklink
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", target, source],
        shell=False, capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if result.returncode != 0:
        message = (result.stdout or result.stderr or "").strip()
        if "privilege" in message.lower() or "权限" in message:
            return "创建目录联接需要权限：%s；可改用「复制」模式" % message[:200]
        return "创建目录联接失败：%s" % message[:300]
    return None


def apply_plan(old_root, new_root, categories, mode="junction", backup=True):
    plan = build_plan(old_root, new_root, categories)
    if not plan.get("ok"):
        return plan
    if mode not in ("junction", "copy"):
        return {"ok": False, "error": "模式只能是 junction 或 copy", "entries": []}
    batch_id = "mig_" + time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:4]
    items, errors = [], []
    for entry in plan["entries"]:
        target, source = entry["target"], entry["source"]
        if not os.path.isdir(source):
            errors.append("%s：源目录不存在" % entry["category"])
            continue
        backup_path = ""
        if os.path.exists(target):
            if entry["target_exists"]:
                if not backup:
                    errors.append("%s：目标已存在且非空，未勾选备份" % entry["category"])
                    continue
                backup_path = target + ".bak-" + time.strftime("%Y%m%d%H%M%S")
                try:
                    os.rename(target, backup_path)
                except OSError as exc:
                    errors.append("%s：备份失败 %s" % (entry["category"], exc))
                    continue
            else:
                try:
                    os.rmdir(target)
                except OSError as exc:
                    errors.append("%s：空目录清理失败 %s" % (entry["category"], exc))
                    continue
        if mode == "junction":
            error = _make_junction(target, source)
            action = "junction"
        else:
            try:
                shutil.copytree(source, target)
                error = None
            except (OSError, shutil.Error) as exc:
                error = str(exc)
            action = "copy"
        if error:
            errors.append("%s：%s" % (entry["category"], error))
            if backup_path and not os.path.exists(target):
                try:
                    os.rename(backup_path, target)
                except OSError:
                    pass
            continue
        items.append({
            "category": entry["category"],
            "action": action,
            "source": source,
            "target": target,
            "backup": backup_path,
            "files": entry["files"],
        })
    if items:
        manifest = _load_manifest()
        manifest["batches"].append({
            "id": batch_id,
            "created_at": schema.now_iso(),
            "mode": mode,
            "old_root": plan["old_root"],
            "new_root": plan["new_root"],
            "items": items,
        })
        _save_manifest(manifest)
    return {"ok": not errors, "batch_id": batch_id, "mode": mode,
            "entries": items, "errors": errors}


def manifest_list():
    return _load_manifest().get("batches") or []


def _is_reparse_point(path):
    """Windows 目录联接/符号链接：回滚时只能删链接，不能删到源目录。"""
    try:
        info = os.stat(path, follow_symlinks=False)
        return bool(getattr(info, "st_file_attributes", 0) & 0x400)
    except OSError:
        return os.path.islink(path)


def rollback(batch_id):
    manifest = _load_manifest()
    batch = next((item for item in manifest["batches"] if item.get("id") == batch_id), None)
    if not batch:
        return {"ok": False, "error": "找不到迁移批次：%s" % batch_id, "errors": []}
    new_root = os.path.abspath(batch.get("new_root") or "")
    errors, done = [], []
    for item in reversed(batch.get("items") or []):
        target = os.path.abspath(item.get("target") or "")
        if not target.startswith(new_root + os.sep):
            errors.append("%s：目标路径不在新目录内，已跳过" % item.get("category"))
            continue
        try:
            if _is_reparse_point(target):
                os.rmdir(target)
            elif os.path.isdir(target):
                shutil.rmtree(target)
            elif os.path.exists(target):
                os.remove(target)
            backup = item.get("backup") or ""
            if backup and os.path.isdir(backup):
                os.rename(backup, target)
            done.append(item.get("category"))
        except OSError as exc:
            errors.append("%s：%s" % (item.get("category"), exc))
    if not errors:
        manifest["batches"] = [b for b in manifest["batches"]
                               if b.get("id") != batch_id]
        _save_manifest(manifest)
    return {"ok": not errors, "restored": done, "errors": errors}
