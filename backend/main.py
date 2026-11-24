#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动本地 Web 服务。

用法：
    python -m backend.main
    python backend/main.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 允许直接执行 `python backend/main.py`
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.web.server import main  # noqa: E402

if __name__ == "__main__":
    os.environ.setdefault("PORT", "8765")
    raise SystemExit(main())
