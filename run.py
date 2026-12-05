# -*- coding: utf-8 -*-
"""入口：全局异常落盘（崩溃遗言），便于无控制台模式下诊断闪退。"""
import os
import sys
import traceback


def _crash_log_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


if __name__ == "__main__":
    try:
        from app.main import run
        run()
    except Exception:
        try:
            with open(os.path.join(_crash_log_dir(), "crash.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
