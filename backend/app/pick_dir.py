# -*- coding: utf-8 -*-
"""弹出系统「选择文件夹」对话框，供 Web 端调用。

由后端以子进程方式启动，路径结果写入 argv 指定的 JSON 文件：
    python -m app.pick_dir <初始目录> <结果文件>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def run_picker(argv: list[str]) -> int:
    out_path = Path(argv[-1]) if len(argv) >= 4 else None
    initial = argv[-2] if len(argv) >= 3 else ""

    result: dict[str, str] = {"path": ""}
    root = None
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        root.update()

        kwargs: dict[str, object] = {"title": "选择下载保存目录", "mustexist": False}
        if initial and Path(initial).is_dir():
            kwargs["initialdir"] = initial
        selected = filedialog.askdirectory(**kwargs)
        result["path"] = selected or ""
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass

    if out_path:
        try:
            out_path.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
        except OSError:
            pass
    else:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(run_picker(sys.argv))
