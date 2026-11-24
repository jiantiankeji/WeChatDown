# -*- coding: utf-8 -*-
"""用 VSS 卷影副本读取被微信独占锁定的 Cookies，并解密关键项（需管理员）。

创建快照与复制由 scripts/vss_copy.ps1 完成（PowerShell 的 WMI 调用更可靠），
本脚本负责读取复制出来的 Cookies 并用 DPAPI + AES-GCM 解密。

用法（管理员）：
    backend\\.venv\\Scripts\\python.exe scripts\\extract_cookies_vss.py
"""

from __future__ import annotations

import base64
import ctypes
import json
import sqlite3
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "data" / "wechat_cookies.json"
LOG_PATH = ROOT / "data" / "cookies_vss_out.txt"
PS1 = ROOT / "scripts" / "vss_copy.ps1"

KEY_COOKIES = {"wxtoken", "appmsg_token", "sessionid", "wxcate", "wxuin", "poc_token"}


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def copy_via_vss() -> Path | None:
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(PS1),
        ],
        capture_output=True,
        text=True,
        timeout=240,
    )
    if proc.stdout:
        print(proc.stdout)
    if proc.stderr:
        print("stderr:", proc.stderr[:1500])
    for line in (proc.stdout or "").splitlines():
        if line.startswith("DONE:"):
            path = Path(line[5:].strip())
            return path if path.exists() else None
    return None


def load_aes_key(profile_dir: Path):
    state = profile_dir / "Local State"
    if not state.exists():
        print("  缺少 Local State")
        return None
    try:
        data = json.loads(state.read_text("utf-8"))
        encrypted = base64.b64decode(data["os_crypt"]["encrypted_key"])
    except Exception as exc:
        print(f"  Local State 解析失败：{type(exc).__name__} {exc}")
        return None
    if encrypted.startswith(b"DPAPI"):
        encrypted = encrypted[5:]
    try:
        import win32crypt

        return win32crypt.CryptUnprotectData(encrypted, None, None, None, 0)[1]
    except Exception as exc:
        print(f"  DPAPI 解密失败：{type(exc).__name__} {exc}")
        return None


def decrypt_value(value: bytes, key: bytes):
    if not value:
        return None
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception as exc:
        print(f"  缺少 cryptography：{exc}")
        return None
    if value.startswith((b"v10", b"v11")):
        nonce = value[3:15]
        ciphertext = value[15:]
        try:
            return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8", "ignore")
        except Exception:
            return None
    try:
        return value.decode("utf-8", "ignore")
    except Exception:
        return None


def mask(value: str) -> str:
    if not value:
        return ""
    return value[:6] + "***" + value[-4:] if len(value) > 12 else "***"


def main() -> int:
    if not is_admin():
        print("需要管理员权限")
        return 2

    tmp = copy_via_vss()
    if tmp is None:
        print("VSS 复制失败（快照创建或复制未完成）")
        return 1

    collected: dict[str, dict[str, str]] = {}
    for profile_dir in sorted(tmp.iterdir()):
        if not profile_dir.is_dir() or not (profile_dir / "Cookies").exists():
            continue
        print(f"\n== {profile_dir.name}")
        key = load_aes_key(tmp)
        if key is None:
            continue
        try:
            con = sqlite3.connect(str(profile_dir / "Cookies"))
            rows = list(
                con.execute("select host_key, name, value, encrypted_value from cookies")
            )
            con.close()
        except Exception as exc:
            print(f"  读取 cookies 失败：{type(exc).__name__} {exc}")
            continue

        items = {}
        for _host, name, value, encrypted in rows:
            if name in KEY_COOKIES:
                plain = value or decrypt_value(encrypted, key)
                if plain:
                    items[name] = plain
        print(f"  cookies={len(rows)} 关键项={ {k: mask(v) for k, v in items.items()} }")
        if items:
            collected[profile_dir.name] = items

    if collected:
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(collected, ensure_ascii=False, indent=2), "utf-8")
        print(f"\n已保存 {OUT_JSON}")
    else:
        print("\n没有解出关键 cookie")
    return 0


if __name__ == "__main__":
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fh = LOG_PATH.open("w", encoding="utf-8", buffering=1)
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = fh
    try:
        code = main()
    except BaseException:
        traceback.print_exc(file=fh)
        code = 1
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        fh.close()
    raise SystemExit(code)
