# -*- coding: utf-8 -*-
"""本机数据库与对象存储配置。敏感值只写入 data 目录，不返回给前端。"""

from __future__ import annotations

import os

from .. import paths

DB_ENV_KEYS = {
    "host": "MYSQL_HOST",
    "port": "MYSQL_PORT",
    "user": "MYSQL_USER",
    "password": "MYSQL_PASSWORD",
    "database": "MYSQL_DATABASE",
}
LEGACY_DB_ENV_KEYS = {
    "host": "JZYH_DB_HOST",
    "port": "JZYH_DB_PORT",
    "user": "JZYH_DB_USER",
    "password": "JZYH_DB_PASSWORD",
    "database": "JZYH_DB_NAME",
}
OSS_ENV_KEYS = {
    "endpoint": "OSS_ENDPOINT",
    "bucket": "OSS_BUCKET",
    "prefix": "OSS_PREFIX",
    "access_key_id": "OSS_ACCESS_KEY_ID",
    "access_key_secret": "OSS_ACCESS_KEY_SECRET",
}


def read_env_file(filename: str) -> dict[str, str]:
    path = paths.DATA_DIR / filename
    values: dict[str, str] = {}
    try:
        for line in path.read_text("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def _safe_value(value: object, label: str) -> str:
    text = str(value or "").strip()
    if "\n" in text or "\r" in text:
        raise ValueError(f"{label}不能包含换行符")
    return text


def _write_env_file(filename: str, values: dict[str, str]) -> None:
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = paths.DATA_DIR / filename
    temporary = target.with_suffix(target.suffix + ".tmp")
    content = "# 本机私有配置，请勿提交到版本库。\n" + "".join(
        f"{key}={value}\n" for key, value in values.items()
    )
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, target)


def _effective_values(
    filename: str,
    mapping: dict[str, str],
    legacy_mapping: dict[str, str] | None = None,
) -> dict[str, str]:
    local = read_env_file(filename)
    return {
        field: (
            local.get(env_key, "")
            or (local.get((legacy_mapping or {}).get(field, ""), ""))
            or os.environ.get(env_key, "")
            or os.environ.get((legacy_mapping or {}).get(field, ""), "")
        )
        for field, env_key in mapping.items()
    }


def get_integration_settings() -> dict:
    db = _effective_values("db.env", DB_ENV_KEYS, LEGACY_DB_ENV_KEYS)
    oss = _effective_values("oss.env", OSS_ENV_KEYS)
    return {
        "database": {
            "host": db["host"],
            "port": db["port"] or "3306",
            "user": db["user"],
            "database": db["database"],
            "password_configured": bool(db["password"]),
        },
        "oss": {
            "endpoint": oss["endpoint"] or "https://oss-cn-hangzhou.aliyuncs.com",
            "bucket": oss["bucket"],
            "prefix": oss["prefix"],
            "access_key_configured": bool(oss["access_key_id"]),
            "secret_configured": bool(oss["access_key_secret"]),
        },
    }


def _save_section(
    filename: str,
    mapping: dict[str, str],
    payload: object,
    clear_fields: set[str],
) -> None:
    if not isinstance(payload, dict):
        raise ValueError("配置格式不正确")
    existing = read_env_file(filename)
    values: dict[str, str] = {}
    for field, env_key in mapping.items():
        old_key = LEGACY_DB_ENV_KEYS.get(field, "") if filename == "db.env" else ""
        old_value = existing.get(env_key, "") or existing.get(old_key, "")
        incoming = _safe_value(payload.get(field, ""), field)
        if field in clear_fields:
            incoming = ""
        elif field in {"password", "access_key_id", "access_key_secret"} and not incoming:
            incoming = old_value
        values[env_key] = incoming
    _write_env_file(filename, values)


def save_integration_settings(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("配置格式不正确")
    database = payload.get("database") or {}
    oss = payload.get("oss") or {}
    if not isinstance(database, dict) or not isinstance(oss, dict):
        raise ValueError("数据库或 OSS 配置格式不正确")
    try:
        port = int(_safe_value(database.get("port", "3306"), "数据库端口") or "3306")
    except ValueError as exc:
        raise ValueError("数据库端口必须是 1 到 65535 之间的整数") from exc
    if not 1 <= port <= 65535:
        raise ValueError("数据库端口必须是 1 到 65535 之间的整数")
    database = {**database, "port": str(port)}

    # 在写文件前校验两组字段，避免第二组配置无效时只保存了第一组。
    for field in DB_ENV_KEYS:
        _safe_value(database.get(field, ""), field)
    for field in OSS_ENV_KEYS:
        _safe_value(oss.get(field, ""), field)

    clear_db = {"password"} if database.get("clear_password") else set()
    clear_oss = set()
    if oss.get("clear_access_key"):
        clear_oss.add("access_key_id")
    if oss.get("clear_secret"):
        clear_oss.add("access_key_secret")

    _save_section("db.env", DB_ENV_KEYS, database, clear_db)
    _save_section("oss.env", OSS_ENV_KEYS, oss, clear_oss)

    return get_integration_settings()


def resolve_test_values(kind: str, payload: object) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise ValueError("测试配置格式不正确")
    if kind == "database":
        mapping, filename = DB_ENV_KEYS, "db.env"
    elif kind == "oss":
        mapping, filename = OSS_ENV_KEYS, "oss.env"
    else:
        raise ValueError("不支持的配置类型")

    saved = _effective_values(
        filename,
        mapping,
        LEGACY_DB_ENV_KEYS if kind == "database" else None,
    )
    resolved: dict[str, str] = {}
    for field, env_key in mapping.items():
        candidate = _safe_value(payload.get(field, ""), field)
        secret_field = field in {"password", "access_key_id", "access_key_secret"}
        resolved[field] = candidate or saved[field] if secret_field else candidate
    return resolved
