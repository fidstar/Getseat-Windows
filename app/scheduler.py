# -*- coding: utf-8 -*-
"""22:00 定时抢座调度线程 + 常驻挂机循环。"""
import datetime
import threading
import time as _time

from . import grabber
from .grabber import BOOKING_OPEN, BOOKING_CLOSE
from . import libseat_api as api

WATCH_INTERVAL = 5          # 常驻检查间隔（秒）
PRE_OPEN_POLL = 2.0         # 22:00 前 N 秒开始轻轮询
POLL_GAP = 0.35             # 轮询间隔（秒），克制


def next_weekday_hits(cfg):
    """配置里勾选的星期集合（归一化为 0=周一 … 6=周日）。"""
    keys = cfg.get("weekdays") or []
    out = set()
    table = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6,
             "周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6}
    for k in keys:
        if str(k).isdigit():
            out.add((int(k) - 1) % 7)
        else:
            w = table.get(str(k))
            if w is not None:
                out.add(w)
    return out


def plan_for_tomorrow(cfg, tomorrow_weekday):
    """取明天星期对应的独立方案（每个星期必须手动配置）。"""
    key = {0: "一", 1: "二", 2: "三", 3: "四", 4: "五", 5: "六", 6: "日"}[tomorrow_weekday]
    plan = dict(cfg.get("plans", {}).get(key) or {})
    plan["date_key"] = "next"
    plan["room"] = plan.get("room") or 7  # 房间可选；旧配置默认教材教参阅览专区
    return plan


class Watcher(threading.Thread):
    """常驻线程：每晚 22:00 判断明天是否命中星期，命中则开抢。"""

    def __init__(self, session_holder, cfg_holder, log, on_event=None):
        super().__init__(daemon=True)
        self.session_holder = session_holder   # dict{"session": requests.Session|None}
        self.cfg_holder = cfg_holder           # dict{"cfg": {...}}
        self.log = log
        self.on_event = on_event or (lambda kind, **kw: None)  # 通知 UI（如抢座开始/结束）
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def stopped(self):
        return self._stop.is_set()

    def run(self):
        self.log("挂机线程已启动，等待 22:00 抢座窗口", "info")
        while not self.stopped():
            now = datetime.datetime.now()
            today_open = now.replace(hour=22, minute=0, second=0, microsecond=0)
            if now < today_open:
                # 睡到 22:00 前 3 秒（分段睡眠保证 stop 响应）
                delta = (today_open - now).total_seconds()
                self._sleep_interruptible(max(0.0, delta - 3))
                continue
            # 22:00 之后 23:00 之前是窗口
            if now.hour == 22:
                try:
                    self._run_window(now)
                except Exception as e:  # 常驻线程不允许崩溃
                    self.log("抢座线程异常: %r" % e, "error")
                # 窗口内只跑一次，睡过 23:00
                close = now.replace(hour=23, minute=0, second=0, microsecond=0)
                self._sleep_interruptible(max(0.0, (close - datetime.datetime.now()).total_seconds()))
                continue
            # 23:00 之后睡到明早
            tomorrow_open = today_open + datetime.timedelta(days=1)
            self._sleep_interruptible((tomorrow_open - now).total_seconds() - 3)

    def _sleep_interruptible(self, seconds):
        end = _time.time() + max(0.0, seconds)
        while _time.time() < end and not self.stopped():
            _time.sleep(min(1.0, max(0.05, end - _time.time())))

    def _run_window(self, now):
        cfg = self.cfg_holder["cfg"]
        hits = next_weekday_hits(cfg)
        tomorrow = now.date() + datetime.timedelta(days=1)
        if tomorrow.weekday() not in hits:
            self.log("明天 %s 不在预定星期内，今晚跳过" % tomorrow.strftime("%m-%d"), "info")
            return
        session = self.session_holder.get("session")
        if session is None:
            self.log("尚未登录，无法抢座", "error")
            return
        plan = plan_for_tomorrow(cfg, tomorrow.weekday())
        if not plan.get("no"):
            self.log("明天对应的星期方案未配置座位号，跳过", "error")
            return
        self.log("开抢：%s %s号 %s-%s（模式：%s）" % (
            tomorrow.strftime("%m-%d"), plan["no"], plan["start"], plan["end"],
            "接受其他方案" if plan.get("accept_other") else "不接受其他方案"), "info")
        self.on_event("grab_start")

        # 22:00 前 2 秒开始轻轮询：先用"查明天座位"探针确认接口开放
        target_ts = now.replace(hour=22, minute=0, second=0, microsecond=0)
        wait = (target_ts - datetime.datetime.now()).total_seconds()
        if wait > 0:
            self._sleep_interruptible(wait - PRE_OPEN_POLL)
            opened = False
            deadline = _time.time() + (PRE_OPEN_POLL + 25)
            while _time.time() < deadline and not self.stopped():
                try:
                    api.search_seats(session, "next")
                    opened = True
                    break
                except Exception:
                    _time.sleep(POLL_GAP)
            self.log("次日预约已开放" if opened else "22:00 已过但接口仍未开放，直接尝试", "info")

        result = grabber.run_grab(session, plan, self.log,
                                  progress=lambda d, t, desc: self.on_event("progress", done=d, total=t, desc=desc),
                                  stop_flag=self.stopped)
        self.on_event("grab_end", ok=result.ok, message=result.message)
        if result.ok:
            self.log("今晚抢座完成：%s" % result.message, "success")
        else:
            level, reason = (result.message.split("|", 1) + [""])[:2] if "|" in result.message else ("RETRYABLE", result.message)
            self.log("今晚抢座终止：%s" % reason, "error")
