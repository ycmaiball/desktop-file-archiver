"""接口密钥只在本机系统凭据库和当前进程内使用，不回传给 WebView。"""
import hashlib
import os
import threading
import uuid
from urllib.parse import urlsplit

import db


def local_endpoint(url):
    try:
        return urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")
    except ValueError:
        return False


def endpoint(url):
    raw = (url or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        _ = parsed.port
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or "\\" in raw or any(c.isspace() for c in raw)):
            raise ValueError()
    except ValueError:
        raise ValueError("请填写不含账号、密码或查询参数的完整接口地址") from None
    if parsed.scheme == "http" and not local_endpoint(raw):
        raise ValueError("远程接口请使用 HTTPS。本机模型可用 http://localhost:11434/v1")
    return raw


class WindowsStore:
    def read(self, name):
        from win32ctypes.pywin32 import win32cred as cred
        try:
            row = cred.CredRead(name, cred.CRED_TYPE_GENERIC)
        except Exception as exc:
            if exc.args and exc.args[0] == 1168:
                return ""
            raise
        return bytes(row["CredentialBlob"]).decode("utf-16-le") if row else ""

    def write(self, name, key):
        from win32ctypes.pywin32 import win32cred as cred
        cred.CredWrite({"Type": cred.CRED_TYPE_GENERIC,
                        "TargetName": name, "UserName": "DesktopFileArchiver",
                        "CredentialBlob": key,
                        "Persist": cred.CRED_PERSIST_LOCAL_MACHINE})
        if self.read(name) != key:
            raise ValueError("系统未能保存接口密钥")

    def delete(self, name):
        from win32ctypes.pywin32 import win32cred as cred
        try:
            cred.CredDelete(name, cred.CRED_TYPE_GENERIC)
        except Exception as exc:
            if not exc.args or exc.args[0] != 1168:
                raise


class Settings:
    """一个数据库对应独立凭据名。换端点不会把旧服务的密钥带到新服务。"""
    def __init__(self, store=None):
        self.store = store if store is not None else (WindowsStore() if os.name == "nt" else None)
        self.lock = threading.RLock()
        self.session_key = ""
        self.notice = ""
        current = db.get_settings()
        self.profile = current.get("credential_profile") or uuid.uuid4().hex
        if not current.get("credential_profile"):
            db.save_settings({"credential_profile": self.profile})
        if current.get("api_key"):
            try:
                if self.store is None:
                    raise RuntimeError()
                url = endpoint(current.get("api_base_url"))
                if not url:
                    raise ValueError()
                self.store.write(self.name(url), current["api_key"])
                db.save_settings({"api_key": "", "credential_bound": "1"})
            except Exception:
                self.notice = "旧版密钥未能迁移，仍在原库中。请重新保存密钥或点击清除。"

    def name(self, url):
        suffix = hashlib.sha256(url.strip().rstrip("/").encode("utf8")).hexdigest()[:24]
        return f"DesktopFileArchiver/{self.profile}/{suffix}"

    def _key(self, settings):
        if self.session_key:
            return self.session_key
        if self.store is not None and settings.get("credential_bound") == "1":
            try:
                key = self.store.read(self.name(settings.get("api_base_url", "")))
                if key:
                    self.notice = ""
                    return key
            except Exception:
                pass
            self.notice = "无法读取此电脑的 Windows 凭据，请重新输入接口密钥。"
        return ""

    def public(self):
        with self.lock:
            current = db.get_settings()
            result = {k: current[k] for k in db.DEFAULT_SETTINGS if k != "api_key"}
            result.update(has_api_key=bool(self._key(current)), key_notice=self.notice,
                          key_storage="session" if self.session_key else "windows")
            return result

    def runtime(self, overrides=None):
        with self.lock:
            current = db.get_settings()
            data = overrides or {}
            previous = current.get("api_base_url", "").rstrip("/")
            url = endpoint(data.get("api_base_url", previous))
            key = data.get("api_key") or (self._key(current) if url == previous else "")
            if data.get("clear_key"):
                key = ""
            if not url or not (key or local_endpoint(url)):
                raise ValueError("请先在规则与设置中配置接口地址和密钥。本机模型可不填密钥。")
            if not data.get("model_name", current.get("model_name")):
                raise ValueError("请在设置中填写模型名称")
            return {**current, **data, "api_base_url": url, "api_key": key}

    def save(self, changes):
        with self.lock:
            data = dict(changes)
            new_key = data.pop("api_key", "")
            clear = data.pop("clear_key", False)
            previous = db.get_settings()
            old_url = previous.get("api_base_url", "").rstrip("/")
            url = endpoint(data["api_base_url"]) if "api_base_url" in data else old_url
            if "api_base_url" in data:
                data["api_base_url"] = url
            if clear:
                new_key = ""
            if new_key and not url:
                raise ValueError("请先填写接口地址")
            if new_key and len(new_key.encode("utf-16-le")) > 2500:
                raise ValueError("密钥过长，无法保存到凭据库")
            if clear or url != old_url or new_key:
                self.notice = ""
                use_vault = False
                if new_key and self.store is not None:
                    try:
                        self.store.write(self.name(url), new_key)
                        use_vault = True
                    except Exception:
                        pass
                if (previous.get("credential_bound") == "1" and self.store is not None
                        and (url != old_url or not use_vault)):
                    try:
                        self.store.delete(self.name(old_url))
                    except Exception:
                        raise ValueError("旧凭据清除失败，请检查 Windows 凭据管理器") from None
                self.session_key = "" if use_vault else new_key
                if self.session_key:
                    self.notice = "系统凭据库暂不可用，密钥只在本次运行中有效。"
                data.update(api_key="", credential_bound="1" if use_vault else "0")
            db.save_settings(data)
            return self.public()
