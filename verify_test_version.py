# -*- coding: utf-8 -*-
"""Getseat-test v3 校验：语法 + 本轮 8 项功能点。"""
import io
import os
import re
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
print("=== Python 编译 ===")
r = subprocess.run(["python", "-m", "py_compile",
                    os.path.join(BASE, "app", "main.py"),
                    os.path.join(BASE, "app", "libseat_api.py"),
                    os.path.join(BASE, "app", "grabber.py"),
                    os.path.join(BASE, "app", "scheduler.py"),
                    os.path.join(BASE, "app", "config.py")],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
print("returncode:", r.returncode, r.stderr[:800])

html = io.open(os.path.join(BASE, "app", "web", "index.html"), encoding="utf-8").read()
m = re.search(r"<script>(.*?)</script>", html, re.S)
tmp = os.path.join(BASE, "tmp_js_check.js")
io.open(tmp, "w", encoding="utf-8").write(m.group(1))
r2 = subprocess.run(["node", "--check", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
print("=== JS 语法 ===")
print("returncode:", r2.returncode, r2.stderr[:800])
os.remove(tmp)

py_main = io.open(os.path.join(BASE, "app", "main.py"), encoding="utf-8").read()
py_cfg = io.open(os.path.join(BASE, "app", "config.py"), encoding="utf-8").read()

checks = {
    "记住密码勾选": 'id="swRemember"' in html and "remember_password" in py_cfg,
    "自动登录勾选": 'id="swAutoLogin"' in html and "auto_login" in py_cfg,
    "自动登录执行": "auto_login && cfg.remember_password" in html,
    "登录接口传auto": "login(id, pw, remember, autoLogin)" in html and "auto_login=False" in py_main,
    "学号仅数字": 'replace(/[^0-9]/g' in html,
    "密码仅英文": 'replace(/[^\\x21-\\x7E]/g' in html,
    "开始08:00起": "genTimeOpts(480, 1290)" in html,
    "结束08:30起": "510), 1320" in html,
    "模式上下排列": "flex-direction: column" in html,
    "偏好箭头修正": ".pref-field .time-display::after { top: 9px; }" in html,
    "房间下拉组件": 'id="roomDD"' in html and "ddToggle" in html and "roomPickMask" not in html,
    "房间下拉146": 'id="dpRoomDD" style="width:146px"' in html,
    "退出保留逻辑": "remembered" in html and "remembered" in py_main,
    "帮助已更新": "自动登录" in html and "08:00–21:30" in html,
}
for k, v in checks.items():
    print(("PASS " if v else "FAIL ") + k)
