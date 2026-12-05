# -*- coding: utf-8 -*-
"""配置持久化（JSON）。打包后跟随 exe 所在目录，确保数据落在 D 盘工作区。"""
import json
import os
import sys

if getattr(sys, "frozen", False):
    # PyInstaller 打包：exe 所在目录（dist\Getseat\config.json）
    CONFIG_PATH = os.path.join(os.path.dirname(sys.executable), "config.json")
else:
    CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")

DEFAULT = {
    "student_id": "",
    "password": "",          # base64 编码（仅记住密码时保存）
    "remember_password": False,
    "auto_login": False,
    "remember_id": False,
    "weekdays": [],          # ["一","三","五"]，1~7 亦可
    "plans": {},             # 按星期键存独立方案：每个已选星期手动设置预约目标（含 room）
}


def load():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    merged = json.loads(json.dumps(DEFAULT, ensure_ascii=False))
    for k, v in cfg.items():
        if k == "plans":
            # 只接受星期键（过滤掉旧版残留的 global 等）
            for wk, plan in (v or {}).items():
                if wk in WEEKDAY_KEYS:
                    merged["plans"][wk] = plan
        else:
            merged[k] = v
    # 旧配置迁移：有账号密码但无 remember_password 字段 → 视为已记住密码
    if "remember_password" not in cfg and merged.get("student_id") and merged.get("password"):
        merged["remember_password"] = True
        merged["remember_id"] = True
    return merged


def save(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


WEEKDAY_KEYS = ["一", "二", "三", "四", "五", "六", "日"]
