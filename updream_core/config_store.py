"""配置读写：跨进程文件锁、原子替换、v1→v2 迁移与备份。"""

import copy
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime

from . import paths, schema


class ConfigError(Exception):
    pass


class _FileLock:
    """与旧版 proxy_runninghub._SettingsFileLock 使用同一把 workflows.json.lock。"""

    _local = threading.RLock()

    def __init__(self, path):
        self.path = path
        self.fp = None

    def __enter__(self):
        self._local.acquire()
        self.fp = open(self.path, "a+")
        try:
            import msvcrt
            self.fp.seek(0)
            msvcrt.locking(self.fp.fileno(), msvcrt.LK_LOCK, 1)
        except Exception:
            pass
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            import msvcrt
            self.fp.seek(0)
            msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            self.fp.close()
        except Exception:
            pass
        self._local.release()
        return False


def _ordered(data):
    """version 放最前，其余键保持原有顺序。"""
    out = {"version": data.get("version", schema.CONFIG_VERSION)}
    for key, value in data.items():
        if key != "version":
            out[key] = value
    return out


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise ConfigError("配置文件不存在：%s" % path)
    except json.JSONDecodeError as exc:
        raise ConfigError("配置文件 JSON 解析失败：%s (line %s col %s)"
                          % (path, exc.lineno, exc.colno))


def _default_config():
    """首次运行默认配置：优先使用随包的 workflows.default.json，缺失时退回空白配置。"""
    try:
        with open(paths.DEFAULT_WORKFLOWS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("version"):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return schema.build_empty_config()


class ConfigStore:
    def __init__(self, path=None, backup_path=None):
        self.path = path or paths.WORKFLOWS_FILE
        self.backup_path = backup_path or paths.CONFIG_BACKUP_V1
        self.lock_path = self.path + ".lock"

    # ---------- 读取 ----------

    def read(self):
        return _read_json(self.path)

    def read_raw(self):
        with open(self.path, "rb") as f:
            return f.read()

    def snapshot(self):
        data = self.read()
        issues = schema.validate_config(data)
        return {
            "path": self.path,
            "version": data.get("version", 1),
            "base": copy.deepcopy(data.get("base") or {}),
            "ports": copy.deepcopy(data.get("ports") or []),
            "templates": copy.deepcopy(data.get("templates") or {}),
            "registry": copy.deepcopy(data.get("registry") or {}),
            "migration": copy.deepcopy(data.get("migration") or {}),
            "issues": issues,
            "workflow_count": len(data.get("workflows") or []),
        }

    # ---------- 写入 ----------

    def _write_locked(self, data, rolling_backup=False):
        if rolling_backup:
            self._rolling_backup_locked()
        payload = _ordered(data)
        directory = os.path.dirname(self.path) or "."
        fd, tmp = tempfile.mkstemp(prefix="workflows.", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def _rolling_backup_locked(self):
        if not os.path.exists(self.path):
            return
        backup_dir = os.path.join(paths.DATA_DIR, "config_backups")
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = os.path.join(backup_dir, "workflows_%s.json" % stamp)
        try:
            shutil.copy2(self.path, dst)
        except OSError:
            return
        backups = sorted(
            (os.path.join(backup_dir, n) for n in os.listdir(backup_dir)
             if n.startswith("workflows_") and n.endswith(".json")),
            key=lambda p: os.path.getmtime(p),
        )
        for old in backups[:-20]:
            try:
                os.remove(old)
            except OSError:
                pass

    def write(self, data, rolling_backup=True):
        with _FileLock(self.lock_path):
            self._write_locked(data, rolling_backup=rolling_backup)

    def mutate(self, mutator, rolling_backup=True):
        """在锁内基于磁盘最新内容修改，避免多进程互相覆盖。"""
        with _FileLock(self.lock_path):
            data = self.read()
            result = mutator(data)
            self._write_locked(data, rolling_backup=rolling_backup)
            return result

    # ---------- 迁移 ----------

    def ensure_v2(self):
        """首次调用时备份 v1 并补齐 v2 结构；重复调用幂等。"""
        with _FileLock(self.lock_path):
            if not os.path.exists(self.path):
                self._write_locked(_default_config(), rolling_backup=False)
            data = self.read()
            version = int(data.get("version") or 1)
            backup_path = ""
            if version < schema.CONFIG_VERSION:
                if not os.path.exists(self.backup_path):
                    shutil.copy2(self.path, self.backup_path)
                backup_path = self.backup_path
                schema.migrate_v1_to_v2(data)
                paths.normalize_config_paths(data)
                self._write_locked(data, rolling_backup=True)
                return {
                    "migrated": True,
                    "changed": True,
                    "version": schema.CONFIG_VERSION,
                    "backup": backup_path,
                    "issues": schema.validate_config(data),
                }
            changed = schema.ensure_v2_sections(data)
            # 旧版本可能保存了绝对路径；启动时统一改成可迁移形式
            normalized = paths.normalize_config_paths(data)
            if changed or normalized:
                self._write_locked(data, rolling_backup=True)
            return {
                "migrated": False,
                "changed": bool(changed or normalized),
                "normalized": normalized,
                "version": data.get("version", schema.CONFIG_VERSION),
                "backup": "",
                "issues": schema.validate_config(data),
            }

    # ---------- settings（兼容旧字段） ----------

    def update_settings(self, patch):
        def mutator(data):
            settings = data.setdefault("settings", {})
            settings.update(patch or {})
            return copy.deepcopy(settings)
        return self.mutate(mutator)

    # ---------- base ----------

    def update_base(self, section, values):
        if section not in ("comfyui", "llm", "runninghub"):
            raise ConfigError("未知底座：%s" % section)

        def mutator(data):
            base = data.setdefault("base", {})
            target = base.setdefault(section, {})
            target.update(values or {})
            return copy.deepcopy(target)
        return self.mutate(mutator)

    # ---------- ports ----------

    def list_ports(self):
        return copy.deepcopy(self.read().get("ports") or [])

    def get_port(self, port_id):
        for port in self.read().get("ports") or []:
            if str(port.get("id")) == str(port_id):
                return copy.deepcopy(port)
        return None

    def upsert_port(self, port):
        if not port or not port.get("id"):
            raise ConfigError("端口配置缺少 id")
        mutator_result = {}

        def mutator(data):
            ports = data.setdefault("ports", [])
            for index, existing in enumerate(ports):
                if str(existing.get("id")) == str(port.get("id")):
                    merged = copy.deepcopy(existing)
                    merged.update(port)
                    merged["updated_at"] = schema.now_iso()
                    ports[index] = merged
                    mutator_result.update(merged)
                    return merged
            created = copy.deepcopy(port)
            created.setdefault("created_at", schema.now_iso())
            created["updated_at"] = schema.now_iso()
            ports.append(created)
            mutator_result.update(created)
            return created

        self.mutate(mutator)
        return copy.deepcopy(mutator_result)

    def delete_port(self, port_id):
        def mutator(data):
            ports = data.get("ports") or []
            kept = [p for p in ports if str(p.get("id")) != str(port_id)]
            data["ports"] = kept
            return len(ports) - len(kept)
        return self.mutate(mutator)

    # ---------- workflows ----------

    def workflows(self):
        return copy.deepcopy(self.read().get("workflows") or [])

    def workflow(self, workflow_id):
        for wf in self.workflows():
            if wf.get("id") == workflow_id:
                return wf
        return None

    def rename_workflow(self, workflow_id, name):
        name = (name or "").strip()
        if not name:
            raise ConfigError("工作流名称不能为空")

        def mutator(data):
            for wf in data.get("workflows") or []:
                if wf.get("id") == workflow_id:
                    wf["name"] = name
                    registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
                    registry["updated_at"] = schema.now_iso()
                    return True
            raise ConfigError("工作流不存在：%s" % workflow_id)

        return self.mutate(mutator)

    def set_workflow_flags(self, workflow_id, archived=None, tags=None):
        def mutator(data):
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            if archived is not None:
                registry["archived"] = bool(archived)
            if tags is not None:
                registry["tags"] = list(tags)
            registry["updated_at"] = schema.now_iso()
            return True

        return self.mutate(mutator)

    def delete_workflow(self, workflow_id):
        def mutator(data):
            workflows = data.get("workflows") or []
            kept = [wf for wf in workflows if wf.get("id") != workflow_id]
            if len(kept) == len(workflows):
                raise ConfigError("工作流不存在：%s" % workflow_id)
            data["workflows"] = kept
            registry = data.get("registry") or {}
            registry.pop(workflow_id, None)
            return True

        return self.mutate(mutator)

    def update_registry(self, workflow_id, patch):
        def mutator(data):
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            registry.update(patch or {})
            registry["updated_at"] = schema.now_iso()
            return copy.deepcopy(registry)
        return self.mutate(mutator)

    # ---------- templates ----------

    def update_template(self, kind, template_id, patch):
        if kind not in ("prompt", "upscale", "interp", "long_video"):
            raise ConfigError("未知模板类型：%s" % kind)

        def mutator(data):
            templates = data.setdefault("templates", {}).setdefault(kind, [])
            for index, tpl in enumerate(templates):
                if tpl.get("id") == template_id:
                    merged = copy.deepcopy(tpl)
                    merged.update(patch or {})
                    merged["updated_at"] = schema.now_iso()
                    templates[index] = merged
                    return copy.deepcopy(merged)
            created = {"id": template_id}
            created.update(patch or {})
            created["updated_at"] = schema.now_iso()
            templates.append(created)
            return copy.deepcopy(created)

        return self.mutate(mutator)

    def delete_template(self, kind, template_id):
        def mutator(data):
            templates = data.get("templates") or {}
            items = templates.get(kind) or []
            kept = [t for t in items if t.get("id") != template_id]
            templates[kind] = kept
            return len(items) - len(kept)
        return self.mutate(mutator)
