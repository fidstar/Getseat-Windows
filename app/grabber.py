# -*- coding: utf-8 -*-
"""抢座核心逻辑：双模式、邻近换座、时间偏移、重试策略。"""
import re
import time as _time
import datetime

from . import libseat_api as api
from .libseat_api import ApiError

BOOKING_OPEN = 22 * 60          # 22:00 次日座位开放（分钟数，仅作语义标记，勿用于时段过滤）
BOOKING_CLOSE = 23 * 60         # 23:00 窗口关闭
END_LIMIT = 22 * 60             # 结束时间最晚 22:00（用户要求）
STEP = 30                       # 时间偏移/候选步进：整半时（用户要求，30 分钟一档）


def parse_hhmm(s):
    m = re.match(r"^(\d{1,2})[:：.](\d{2})$", s.strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def time_val_minutes(val):
    """时段接口返回的 time 属性值 → 分钟数。

    实测（2026-11-17）：ajaxGetTime/ajaxGetEndTime 的 time 属性是纯分钟数字符串（如 "1260"=21:00），
    兼容 "HH:MM" 格式以防服务端变化。
    """
    s = str(val).strip()
    m = re.match(r"^(\d{1,2})[:：](\d{2})$", s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    if s.isdigit():
        return int(s)
    return None


def fmt_hhmm(minutes):
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def seat_no_equal(a, b):
    """座位号等值比较：'035' 与 '35' 视为同一座位。"""
    try:
        return int(re.sub(r"^[0]+", "", str(a).strip()) or "0") == \
               int(re.sub(r"^[0]+", "", str(b).strip()) or "0")
    except ValueError:
        return str(a).strip() == str(b).strip()


def neighbor_order(target_no, all_nos):
    """邻近优先：按与目标座位号的数值距离排序其余座位号。"""
    try:
        t = int(re.sub(r"^[0]+", "", str(target_no).strip()) or 0)
    except ValueError:
        return list(all_nos)
    scored = []
    for n in all_nos:
        try:
            v = int(re.sub(r"^[0]+", "", str(n).strip()) or 0)
            scored.append((abs(v - t), n))
        except ValueError:
            scored.append((10 ** 6, n))
    scored.sort(key=lambda x: x[0])
    return [n for _, n in scored]


def build_start_candidates(target_start, pref_range, accept_diff_start):
    """生成开始时间候选序列（分钟数列表）。

    pref_range: (lo, hi) 分钟数 或 None。目标必须在范围内（配置校验保证）。
    勾选接受不同开始时间：前后都试，15 分钟步进，限制在偏好范围内。
    未勾选：只返回目标本身。
    """
    target = parse_hhmm(target_start)
    if target is None:
        return []
    if not accept_diff_start:
        return [target]
    lo, hi = pref_range if pref_range else (target, target)
    cands = []
    # 先往后再往前交替
    for offset in range(0, max(hi - target, target - lo) + STEP, STEP):
        for v in (target + offset, target - offset):
            if lo <= v <= hi and v not in cands and v < END_LIMIT:
                cands.append(v)
        if target + offset > hi and target - offset < lo:
            break
    return cands


class GrabResult:
    def __init__(self, ok, message, detail=None):
        self.ok = ok
        self.message = message
        self.detail = detail or {}


def _try_one(session, csrf_holder, date_key, seat, start_min, end_min, log):
    """对单个 (座位, 起止) 方案执行一次完整预约尝试。"""
    try:
        slots = api.get_time_slots(session, seat.seat_id, date_key)
    except ApiError as e:
        log("时段接口异常: %s" % e, "error")
        return GrabResult(False, "RETRYABLE|时段接口异常")
    if not slots.starts:
        return GrabResult(False, "RETRYABLE|座位 %s 无可约时段（可能未开放或已满）" % seat.no)
    start_val = None
    for _text, val in slots.starts:
        vm = time_val_minutes(val)
        if vm == start_min or _text == fmt_hhmm(start_min):
            start_val = val
            break
    if start_val is None:
        return GrabResult(False, "RETRYABLE|座位 %s 不支持 %s 开始" % (seat.no, fmt_hhmm(start_min)))
    try:
        ends = api.get_end_times(session, seat.seat_id, start_val, date_key)
    except ApiError as e:
        log("结束时段接口异常: %s" % e, "error")
        return GrabResult(False, "RETRYABLE|结束时段接口异常")
    end_val = None
    for _text, val in ends:
        vm = time_val_minutes(val)
        if vm == end_min or _text == fmt_hhmm(end_min):
            end_val = val
            break
    if end_val is None:
        return GrabResult(False, "RETRYABLE|座位 %s 不支持结束于 %s" % (seat.no, fmt_hhmm(end_min)))
    ok, msg = api.reserve(session, csrf_holder["form"], date_key, seat.seat_id, start_val, end_val)
    if ok:
        csrf_holder["form"] = api.get_reserve_form(session)  # token 一次性，刷新备用
    return GrabResult(ok, msg, {"seat_no": seat.no, "start": fmt_hhmm(start_min), "end": fmt_hhmm(end_min)})


def run_grab(session, plan, log, progress=None, stop_flag=None):
    """执行一次抢座任务。

    plan: dict(no=座位号, start="HH:MM", end="HH:MM", accept_other=bool,
               accept_seat=bool, accept_start=bool, accept_end=bool,
               pref_start="HH:MM", pref_end="HH:MM", date_key="next")
    log(msg, level)；progress(done, total, current_desc)；stop_flag(): bool
    返回 GrabResult。
    """
    date_key = plan.get("date_key", "next")
    start_min = parse_hhmm(plan["start"])
    end_min = parse_hhmm(plan["end"])
    if start_min is None or end_min is None:
        return GrabResult(False, "HARD_STOP|开始/结束时间格式不对（应为 HH:MM）")
    if end_min <= start_min:
        return GrabResult(False, "HARD_STOP|结束时间必须晚于开始时间")
    duration = end_min - start_min

    # 新配置用统一开关 accept_time（合并原 accept_start/accept_end）；旧配置兼容
    accept_time = plan.get("accept_time")
    if accept_time is None:
        accept_time = bool(plan.get("accept_start")) or bool(plan.get("accept_end"))
    accept_time = bool(accept_time)

    pref_range = None
    if accept_time and plan.get("pref_start") and plan.get("pref_end"):
        lo, hi = parse_hhmm(plan["pref_start"]), parse_hhmm(plan["pref_end"])
        if lo is None or hi is None or lo > hi:
            return GrabResult(False, "HARD_STOP|偏好时间段格式不对")
        pref_range = (lo, hi)

    csrf_holder = {"form": None}

    # ---- 候选方案生成 ----
    # 每个候选 = (seat, start_min, end_min)
    try:
        seats = api.search_seats(session, date_key, int(plan.get("room") or api.ROOM_JIAOCAI))
    except ApiError as e:
        return GrabResult(False, "HARD_STOP|查询座位失败: %s" % e)
    free = [s for s in seats if s.is_free]

    candidates = []

    # 主方案：指定座位 + 指定时段（无论是否接受变招都先试原方案）
    target = next((s for s in free if seat_no_equal(s.no, plan["no"])), None)
    if target is not None:
        candidates.append((target, start_min, end_min))

    if plan.get("accept_other"):
        # 变招一：接受不同座位 → 邻近优先的空闲座位
        alt_seats = []
        if plan.get("accept_seat"):
            ordered = neighbor_order(plan["no"], [s.no for s in free])
            by_no = {seat_no_equal_key(s.no): s for s in free}
            for n in ordered:
                s = by_no.get(seat_no_equal_key(n))
                if s and (target is None or s.seat_id != target.seat_id):
                    alt_seats.append(s)
        else:
            alt_seats = [target] if target else []

        start_cands = build_start_candidates(
            plan["start"], pref_range, accept_time)
        if not accept_time:
            start_cands = [start_min]

        for s in alt_seats:
            for st in start_cands:
                if accept_time:
                    en = st + duration
                    if en > END_LIMIT:
                        continue
                else:
                    en = end_min
                if en <= st:
                    continue
                candidates.append((s, st, en))

    if not candidates:
        return GrabResult(False, "RETRYABLE|没有可尝试的方案（目标座位不在空闲列表且未开启备选，或无空闲座位）")

    # ---- 执行 ----
    total = len(candidates)
    retries_left = 5 if not plan.get("accept_other") else 3
    attempt = 0
    max_attempts = total * (retries_left + 1)

    done = 0
    hard_stop = None
    for round_no in range(retries_left + 1):
        for idx, (seat, st, en) in enumerate(candidates):
            if stop_flag and stop_flag():
                return GrabResult(False, "HARD_STOP|用户手动停止")
            if csrf_holder["form"] is None:
                try:
                    csrf_holder["form"] = api.get_reserve_form(session)
                except ApiError as e:
                    return GrabResult(False, "HARD_STOP|%s" % e)
            attempt += 1
            desc = "座位%s %s-%s（第%d/%d个方案，第%d轮）" % (
                seat.no, fmt_hhmm(st), fmt_hhmm(en), idx + 1, total, round_no + 1)
            log("尝试 %s" % desc, "info")
            if progress:
                progress(attempt, max_attempts, desc)
            res = _try_one(session, csrf_holder, date_key, seat, st, en, log)
            if res.ok:
                log("√ %s" % res.message, "success")
                return res
            level, reason = (res.message.split("|", 1) + [""])[:2] if "|" in res.message else ("RETRYABLE", res.message)
            log("× %s：%s" % (desc, reason), "error" if level != "RETRYABLE" else "info")
            if level == "HARD_STOP" or level == "SESSION_DEAD":
                hard_stop = reason
                break
            if level == "NEED_CAPTCHA":
                return GrabResult(False, "HARD_STOP|" + reason)
            _time.sleep(0.5)  # 克制节奏
        if hard_stop:
            break
        if round_no < retries_left:
            log("所有方案本轮失败，%d 秒后开始第 %d 轮重试" % (2, round_no + 2), "info")
            _time.sleep(2)

    if hard_stop:
        return GrabResult(False, "HARD_STOP|" + hard_stop)
    return GrabResult(False, "RETRYABLE|所有 %d 个方案（含 %d 轮重试）均失败" % (total, retries_left + 1))


def seat_no_equal_key(no):
    try:
        return int(re.sub(r"^[0]+", "", str(no).strip()) or 0)
    except ValueError:
        return str(no).strip()
