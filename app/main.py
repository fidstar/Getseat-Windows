# -*- coding: utf-8 -*-
"""Getseat 入口：pywebview 窗口 + 前后端桥接。"""
import json
import os
import sys
import threading
import datetime
import webbrowser

import webview

from . import cas, libseat_api as api, grabber, config as cfg_mod, scheduler

STATE = {"session": None, "cfg": None, "student_id": ""}
LOGS = []          # (timestamp, level, message)
LOG_LOCK = threading.Lock()
WATCHER = None
GRAB_THREAD = None
GRAB_STOP = threading.Event()
UI_WINDOW = None
WINDOW_TITLE = "HZAU图书馆座位辅助预约工具"


def log(msg, level="info"):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    with LOG_LOCK:
        LOGS.append((ts, level, msg))
        if len(LOGS) > 2000:
            del LOGS[:len(LOGS) - 2000]
    if UI_WINDOW is not None:
        try:
            UI_WINDOW.evaluate_js("window.pushLog && window.pushLog(%s)"
                                  % json.dumps({"t": ts, "level": level, "msg": msg}, ensure_ascii=False))
        except Exception:
            pass


class JsApi:
    """暴露给前端 JS 的方法集（window.pywebview.api.xxx）。"""

    # ---------- 登录 ----------
    def login(self, student_id, password, remember, auto_login=False):
        session = _new_session()
        try:
            cas.login(session, student_id.strip(), password)
        except cas.CasLoginError as e:
            return {"ok": False, "message": str(e)}
        STATE["session"] = session
        STATE["student_id"] = student_id.strip()
        cfg = STATE["cfg"]
        # 按“记住密码”勾选决定是否保存学号密码；自动登录依赖记住密码
        import base64
        remember = bool(remember) or bool(auto_login)
        cfg["remember_password"] = remember
        cfg["auto_login"] = bool(auto_login) and remember
        cfg["remember_id"] = remember
        if remember:
            cfg["student_id"] = student_id.strip()
            cfg["password"] = base64.b64encode(password.encode("utf-8")).decode("ascii")
        else:
            cfg["student_id"] = ""
            cfg["password"] = ""
        cfg_mod.save(cfg)
        log("登录成功，欢迎你，%s" % _display_name(session), "success")
        threading.Thread(target=_post_login_refresh, daemon=True).start()
        return {"ok": True, "message": "登录成功"}

    def is_logged_in(self):
        return STATE["session"] is not None

    def logout(self):
        """退出登录：停挂机、清会话、清空预约数据。

        若此前勾选了“记住密码”，保留学号密码与自动登录设置，方便再次登录；
        未勾选则全部清空。
        """
        global WATCHER
        if WATCHER:
            WATCHER.stop()
            WATCHER = None
        GRAB_STOP.set()
        STATE["session"] = None
        STATE["student_id"] = ""
        old = STATE["cfg"] or {}
        remember = bool(old.get("remember_password"))
        import copy
        new_cfg = copy.deepcopy(cfg_mod.DEFAULT)
        if remember:
            new_cfg["student_id"] = old.get("student_id", "")
            new_cfg["password"] = old.get("password", "")
            new_cfg["remember_password"] = True
            new_cfg["auto_login"] = bool(old.get("auto_login"))
            new_cfg["remember_id"] = True
        STATE["cfg"] = new_cfg
        try:
            cfg_mod.save(STATE["cfg"])
        except Exception:
            pass
        with LOG_LOCK:
            LOGS.clear()
        log("已退出登录" + ("（已保留记住的账号密码）" if remember else "，本地账号与预约数据已清空"), "info")
        return {"ok": True, "message": "已退出登录", "remembered": remember}

    def try_resume(self):
        """启动时若工作区存有会话 Cookie 则尝试复用（可选功能）。"""
        return {"ok": STATE["session"] is not None}

    # ---------- 配置 ----------
    def get_config(self):
        return STATE["cfg"]

    def save_config(self, cfg_json):
        try:
            cfg = json.loads(cfg_json)
        except ValueError:
            return {"ok": False, "message": "配置格式错误"}
        weekdays = cfg.get("weekdays") or []
        if not weekdays:
            return {"ok": False, "message": "请至少选择一个预定星期，否则无法抢座"}
        STATE["cfg"] = cfg
        cfg_mod.save(cfg)
        log("配置已保存，定时任务按预定星期执行", "info")
        return {"ok": True}

    # ---------- 挂机 ----------
    def start_watch(self):
        global WATCHER
        if STATE["session"] is None:
            return {"ok": False, "message": "请先登录"}
        if not (STATE["cfg"].get("weekdays") or []):
            return {"ok": False, "message": "请至少选择一个预定星期，否则无法抢座"}
        if WATCHER and WATCHER.is_alive():
            return {"ok": True, "message": "已在挂机中"}
        WATCHER = scheduler.Watcher(STATE, {"cfg": STATE["cfg"]}, log, _on_watcher_event)
        WATCHER.start()
        return {"ok": True, "message": "已开始挂机，每晚 22:00 自动开抢"}

    def stop_watch(self):
        global WATCHER
        if WATCHER:
            WATCHER.stop()
            WATCHER = None
            GRAB_STOP.set()
            log("已停止挂机", "info")
            return {"ok": True, "message": "已停止"}
        return {"ok": True, "message": "当前未在挂机"}

    # ---------- 手动抢 ----------
    def manual_grab(self):
        global GRAB_THREAD
        if STATE["session"] is None:
            return {"ok": False, "message": "请先登录"}
        now = datetime.datetime.now()
        if not (now.hour == 22):
            return {"ok": False, "message": "手动抢座仅在每晚 22:00–23:00 开放，平时请挂机"}
        plan = scheduler.plan_for_tomorrow(STATE["cfg"], (now.date() + datetime.timedelta(days=1)).weekday())
        if not plan.get("no"):
            return {"ok": False, "message": "明天对应的星期方案未配置座位号"}
        if GRAB_THREAD and GRAB_THREAD.is_alive():
            return {"ok": False, "message": "抢座已在进行中"}
        GRAB_STOP.clear()
        GRAB_THREAD = threading.Thread(target=_run_manual, args=(plan,), daemon=True)
        GRAB_THREAD.start()
        return {"ok": True, "message": "手动抢座已启动"}

    def stop_grab(self):
        GRAB_STOP.set()
        return {"ok": True, "message": "已发送停止信号"}

    # ---------- 我的预约 ----------
    def get_history(self):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        try:
            active, records, total, used = api.get_history(session, days=7)
        except Exception as e:
            return JsApi._api_err(e)
        return {"ok": True, "active": active, "records": records,
                "total": total, "used_today": used, "daily_limit": 3}

    def cancel_booking(self, booking_id):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "message": "请先登录"}
        try:
            ok, msg = api.cancel_booking(session, booking_id)
        except Exception as e:
            return {"ok": False, "message": "取消异常: %r" % e}
        log(("取消预约 %s：%s" % (booking_id, msg)), "success" if ok else "error")
        return {"ok": ok, "message": msg}

    # ---------- 直接预约 ----------
    @staticmethod
    def _dk(date_key):
        return "" if date_key in ("today", "", None) else "next"

    @staticmethod
    def _window_error(date_key):
        """预约时间窗（新版规则）：
        今天 06:00–22:00 可约当天；22:00–23:00 可约明天；23:00 后全部关闭。

        注意：_dk() 用空字符串表示"今天"、返回 "next" 表示明天，
        因此这里必须用 != "next" 判断今天（不能写 == "today"，那样永远不成立）。
        """
        h = datetime.datetime.now().hour
        if JsApi._dk(date_key) == "next":
            # 明天
            if h == 22:
                return None
            if h < 6 or h >= 23:
                return "次日预约通道已关闭（仅 22:00–23:00 开放）"
            return "明天的座位今晚 22:00–23:00 开放预约"
        # 今天
        if 6 <= h < 22:
            return None
        if h >= 22:
            return "今天的预约通道已关闭（06:00–22:00，图书馆 22:00 闭馆）"
        return "今天 06:00 起开放当日预约"

    @staticmethod
    def _api_err(e):
        """ApiError 转响应：SESSION_DEAD 标记会话失效供前端引导重登。"""
        msg = str(e)
        dead = msg.startswith("SESSION_DEAD")
        return {"ok": False, "dead": dead,
                "message": msg.split("|", 1)[-1] if "|" in msg else msg}

    def get_rooms(self):
        """获取全馆可预约房间列表。"""
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        try:
            rooms = api.get_rooms(session)
        except Exception as e:
            return self._api_err(e)
        return {"ok": True, "rooms": [{"id": rid, "name": name} for rid, name in rooms]}

    def direct_query(self, date_key, room_id=7):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        err = self._window_error(date_key)
        if err:
            return {"ok": False, "dead": False, "message": err}
        try:
            seats = api.search_seats(session, self._dk(date_key), int(room_id or 7))
        except Exception as e:
            return self._api_err(e)
        return {"ok": True, "seats": [
            {"no": x.no, "id": x.seat_id, "free": x.is_free, "status": x.status}
            for x in seats]}

    @staticmethod
    def _start_val_ok(val):
        """开始时段过滤：保留 now（当前时刻）与 ≤21:30 的整半时，超出闭馆规则的不展示。"""
        s = str(val)
        if s == "now":
            return True
        return s.isdigit() and int(s) <= 1290

    @staticmethod
    def _end_val_ok(val):
        """结束时段过滤：只保留 ≤22:00（闭馆）。"""
        s = str(val)
        return s.isdigit() and int(s) <= 1320

    def direct_slots(self, seat_id, date_key):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        try:
            slots = api.get_time_slots(session, int(seat_id), self._dk(date_key))
        except Exception as e:
            return self._api_err(e)
        starts = [{"text": t, "val": v} for t, v in slots.starts if self._start_val_ok(v)]
        return {"ok": True, "starts": starts}

    def direct_ends(self, seat_id, start_val, date_key):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        try:
            ends = api.get_end_times(session, int(seat_id), start_val, self._dk(date_key))
        except Exception as e:
            return self._api_err(e)
        ends = [{"text": t, "val": v} for t, v in ends if self._end_val_ok(v)]
        return {"ok": True, "ends": ends}

    def direct_book(self, seat_id, date_key, start_val, end_val):
        session = STATE["session"]
        if session is None:
            return {"ok": False, "dead": True, "message": "请先登录"}
        err = self._window_error(date_key)
        if err:
            return {"ok": False, "dead": False, "message": err}
        try:
            csrf = api.get_reserve_form(session)
            ok, msg = api.reserve(session, csrf, self._dk(date_key),
                                  int(seat_id), start_val, end_val)
        except Exception as e:
            return self._api_err(e)
        level = "success" if ok else "error"
        reason = msg.split("|", 1)[-1] if "|" in msg else msg
        log("直接预约座位%s %s-%s：%s" % (seat_id, start_val, end_val, reason), level)
        if ok:
            threading.Thread(target=_post_login_refresh, daemon=True).start()
        return {"ok": ok, "dead": False, "message": reason}

    # ---------- 日志 ----------
    def get_logs(self):
        with LOG_LOCK:
            return [{"t": t, "level": lv, "msg": m} for t, lv, m in LOGS]

    def export_csv(self):
        if UI_WINDOW is None:
            return {"ok": False, "message": "界面未就绪"}
        default_name = "getseat_logs_%s.csv" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        result = UI_WINDOW.create_file_dialog(
            webview.SAVE_DIALOG, save_filename=default_name, file_types=("CSV 文件 (*.csv;)",))
        if not result:
            return {"ok": False, "message": "已取消导出"}
        path = result[0] if isinstance(result, (list, tuple)) else result
        with LOG_LOCK:
            rows = list(LOGS)
        import csv
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["时间", "级别", "内容"])
            for t, lv, m in rows:
                w.writerow([t, {"info": "信息", "success": "成功", "error": "失败"}.get(lv, lv), m])
        log("日志已导出：%s" % path, "success")
        return {"ok": True, "message": "已导出到 " + str(path)}

    # ---------- 帮助 ----------
    def open_site(self):
        webbrowser.open("https://libseat.hzau.edu.cn/")
        return {"ok": True}


def _new_session():
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
    return s


def _display_name(session):
    try:
        html = api._get(session, "/self")
        import re
        m = (re.search(r'href=["\']/user/password["\'][^>]*>\s*([^<\s]{2,20})\s*<', html)
             or re.search(r'>([^<\s]{2,15})</a>\s*</strong>', html)
             or re.search(r'欢迎你[，,]\s*([^<\s]{2,15})', html))
        return m.group(1).strip() if m else "同学"
    except Exception:
        return "同学"


def _post_login_refresh():
    try:
        active, records, total, used = api.get_history(STATE["session"], days=7)
        if UI_WINDOW:
            UI_WINDOW.evaluate_js("window.renderHistory && window.renderHistory(%s)"
                                  % json.dumps({"ok": True, "active": active, "records": records, "total": total}, ensure_ascii=False))
        log("检测到 %d 条生效中的预约" % len(active), "info")
    except Exception as e:
        log("拉取预约记录失败: %r" % e, "error")


def _on_watcher_event(kind, **kw):
    if UI_WINDOW is None:
        return
    if kind == "grab_start":
        UI_WINDOW.evaluate_js("window.onGrabStart && window.onGrabStart()")
    elif kind == "grab_end":
        UI_WINDOW.evaluate_js("window.onGrabEnd && window.onGrabEnd(%s)"
                              % json.dumps({"ok": kw.get("ok"), "message": kw.get("message")}, ensure_ascii=False))
    elif kind == "progress":
        UI_WINDOW.evaluate_js("window.onGrabProgress && window.onGrabProgress(%s)"
                              % json.dumps({"done": kw.get("done"), "total": kw.get("total"), "desc": kw.get("desc")}, ensure_ascii=False))


def _run_manual(plan):
    result = grabber.run_grab(STATE["session"], plan, log,
                              progress=lambda d, t, desc: _on_watcher_event("progress", done=d, total=t, desc=desc),
                              stop_flag=GRAB_STOP.is_set)
    _on_watcher_event("grab_end", ok=result.ok, message=result.message)
    if result.ok:
        log("手动抢座成功：%s" % result.message, "success")
    else:
        log("手动抢座终止：%s" % (result.message.split("|", 1)[-1]), "error")


def _ensure_dpi_aware():
    """声明 Per-Monitor DPI 感知，避免 WebView2 界面被系统位图拉伸导致模糊。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _tray_icon_path():
    if hasattr(sys, "_MEIPASS"):
        p = os.path.join(sys._MEIPASS, "web", "icon.png")
    else:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "icon.png")
    return p if os.path.exists(p) else None


def _setup_tray(window):
    """系统托盘：关闭窗口 = 隐藏到托盘继续挂机；托盘菜单可恢复/退出。"""
    try:
        import pystray
        from PIL import Image as PILImage
    except ImportError:
        log("pystray 未安装，托盘功能不可用（最小化到任务栏代替）", "info")
        return None

    icon_path = _tray_icon_path()
    if not icon_path:
        return None

    def on_show(icon, item):
        # 双保险：pywebview show() + Win32 原生唤醒（跨线程偶发失效时兜底）
        try:
            window.show()
        except Exception:
            pass
        try:
            import ctypes
            hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)      # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def on_quit(icon, item):
        # 注意：不能在此线程调 window.destroy()——会被 closing 拦截器拦住导致退不出去；
        # 托盘退出直接强杀进程，干净利落
        try:
            icon.visible = False
            icon.stop()
        except Exception:
            pass
        os._exit(0)

    img = PILImage.open(icon_path)
    menu = pystray.Menu(
        pystray.MenuItem("显示窗口", on_show, default=True),
        pystray.MenuItem("退出程序", on_quit),
    )
    tray = pystray.Icon("Getseat", img, WINDOW_TITLE, menu)
    threading.Thread(target=tray.run, daemon=True).start()

    def on_closing():
        window.hide()
        log("窗口已最小化到系统托盘，程序继续在后台挂机（托盘图标右键可退出）", "info")
        return False  # 阻止真实关闭

    window.events.closing += on_closing
    return tray


def _single_instance_guard():
    """单实例锁：避免多开导致托盘出现多个图标（旧图标残留点击无响应）。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW(None, False, "Getseat_SingleInstance_v2")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            # 已有实例在跑：把它的窗口唤出来，然后退出本进程
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                user32.ShowWindow(hwnd, 9)          # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
            os._exit(0)
    except Exception:
        pass


def run():
    global UI_WINDOW
    _single_instance_guard()
    _ensure_dpi_aware()
    STATE["cfg"] = cfg_mod.load()
    # 界面文件路径：开发模式在工作区根/web，打包后在 sys._MEIPASS/web
    if hasattr(sys, "_MEIPASS"):
        web_dir = os.path.join(sys._MEIPASS, "web")
    else:
        web_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
    index_html = os.path.join(web_dir, "index.html")
    UI_WINDOW = webview.create_window(
        WINDOW_TITLE,
        index_html,
        js_api=JsApi(),
        width=560, height=760,
        min_size=(520, 700),
    )
    # 注意：pywebview Windows(EdgeChromium) 后端不支持 start(icon=) 参数，传了会 native 崩溃；
    # 窗口图标由 PyInstaller --icon 嵌入 exe 后由 WinForms 自动继承
    _setup_tray(UI_WINDOW)
    webview.start(http_server=True)


if __name__ == "__main__":
    run()
