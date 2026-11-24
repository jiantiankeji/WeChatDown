# -*- coding: utf-8 -*-
"""以管理员身份提取并解密微信 WebView 的 Cookies（Chromium v10/v11）。

微信 4.x 的 getmsg 认证依赖 wxtoken 等 cookie，它们存在 radium/web/profiles/*/Network/Cookies，
但文件被微信独占锁定，且值用 DPAPI + AES-GCM 加密。本脚本：

1. 用 robocopy /b（备份模式）复制被锁定的 Cookies 与 Local State；
2. 读取 cookies 表；
3. 用 DPAPI 解出 AES 密钥，再解密 v10/v11 cookie 值；
4. 打印掩码结果，并把结果写入 data/wechat_cookies.json（600 权限不可靠，注意不要公开）。

用法（必须以管理员身份运行）：
    backend\\.venv\\Scripts\\python.exe scripts\\extract_cookies.py
"""

from __future__ import annotations

import base64
import ctypes
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT.parents[0]  # 占位，下面用真实路径
PROFILE_ROOT = Path(
    r"C:\Users\Administrator\AppData\Roaming\Tencent\xwechat\radium\web\profiles"
)
OUT_JSON = ROOT / "data" / "wechat_cookies.json"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def profile_dirs() -> list[Path]:
    result = []
    if not PROFILE_ROOT.exists():
        return result
    for child in PROFILE_ROOT.iterdir():
        if child.is_dir() and (child / "Network" / "Cookies").exists():
            result.append(child)
    return result


def copy_locked(src: Path, dst: Path) -> bool:
    """用 robocopy 备份模式复制被独占锁定的文件。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        proc = subprocess.run(
            ["robocopy", str(src.parent), str(dst.parent), src.name, "/b", "/njh", "/njs", "/nc", "/ns", "/nfl", "/ndl"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return dst.exists()
    except Exception as exc:
        print(f"  robocopy 失败：{type(exc).__name__} {exc}")
        try:
            shutil.copy2(src, dst)
            return True
        except Exception as exc2:
            print(f"  普通复制也失败：{type(exc2).__name__} {exc2}")
            return False


def load_aes_key(profile: Path) -> bytes | None:
    """从 Local State 读取并用 DPAPI 解出 AES 密钥。"""
    local_state = profile / "Local State"
    if not local_state.exists():
        print("  缺少 Local State")
        return None
    try:
        data = json.loads(local_state.read_text("utf-8"))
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


def decrypt_value(value: bytes, key: bytes) -> str | None:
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
            plain = AESGCM(key).decrypt(nonce, ciphertext, None)
            return plain.decode("utf-8", "ignore")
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
        print("需要管理员权限：请右键此脚本以管理员身份运行，或先提权。")
        return 2

    profiles = profile_dirs()
    if not profiles:
        print("未找到微信 WebView profile")
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="wx_cookies_"))
    collected: dict[str, dict[str, str]] = {}

    for profile in profiles:
        print(f"\n== {profile.name}")
        cookies_src = profile / "Network" / "Cookies"
        cookies_dst = tmp / profile.name / "Cookies"
        if not copy_locked(cookies_src, cookies_dst):
            print("  Cookies 复制失败（文件被锁且无备份权限）")
            continue
        key = load_aes_key(profile)
        if key is None:
            print("  无法获得 AES 密钥，跳过解密")
            continue
        try:
            con = sqlite3.connect(str(cookies_dst))
            rows = list(con.execute("select host_key, name, value, encrypted_value from cookies"))
            con.close()
        except Exception as exc:
            print(f"  读取 cookies 失败：{type(exc).__name__} {exc}")
            continue

        items = {}
        for host, name, value, encrypted in rows:
            if name in {"wxtoken", "appmsg_token", "sessionid", "wxcate", "wxuin", "poc_token"}:
                plain = value or decrypt_value(encrypted, key)
                if plain:
                    items[name] = plain
        print(f"  cookies: {len(rows)} | 命中关键项：{ {k: mask(v) for k, v in items.items()} }")
        if items:
            collected[profile.name] = items

    if collected:
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(collected, ensure_ascii=False, indent=2), "utf-8")
        print(f"\n已保存到 {OUT_JSON}（含敏感 cookie，注意不要提交/公开）")
    else:
        print("\n没有解出任何关键 cookie")

    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    log_path = OUT_JSON.parent / "cookies_out.txt"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = log_path.open("w", encoding="utf-8", buffering=1)
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = fh
    try:
        import traceback

        code = main()
    except BaseException:
        import traceback as _tb

        _tb.print_exc(file=fh)
        code = 1
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        fh.close()
    raise SystemExit(code)
