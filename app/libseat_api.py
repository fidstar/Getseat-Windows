# -*- coding: utf-8 -*-
"""libseat.hzau.edu.cn 座位系统接口封装（2026-11-16 抓包实锤版本）"""
import re
import json
from html.parser import HTMLParser
from urllib.parse import urljoin

BASE = "http://libseat.hzau.edu.cn"
BUILDING_LIB = "图书馆"
ROOM_JIAOCAI = 7  # 教材教参阅览专区的房间 ID

TIME_STEP_MIN = 15
CLOSE_HOUR = 22 * 60  # 22:00 闭馆（结束时间最晚不超过）


class ApiError(Exception):
    pass


_LOGIN_MARKERS = ("cas/login", "欢迎登录", "统一身份认证", "请输入学工号")


def _looks_like_login_page(text):
    """识别服务端返回的登录页（会话失效时接口会重定向回登录页）。"""
    return any(mk in text for mk in _LOGIN_MARKERS)


def _get(session, path, params=None, referer=BASE + "/self"):
    headers = {"Referer": referer, "X-Requested-With": "XMLHttpRequest"}
    r = session.get(BASE + path, params=params, headers=headers, timeout=10)
    r.raise_for_status()
    text = r.text
    if _looks_like_login_page(text):
        raise ApiError("SESSION_DEAD|登录态失效，请重新登录")
    return text


def _post_form(session, path, data, referer=BASE + "/"):
    headers = {"Referer": referer}
    r = session.post(BASE + path, data=data, headers=headers, timeout=10, allow_redirects=True)
    return r


def get_reserve_form(session):
    """从 /self 页面解析预约表单的 CSRF 字段。

    实测（2026-11-17 22:xx）：表单 <form action="/selfRes" id="reserveForm"> 内：
      SYNCHRONIZER_TOKEN = uuid，SYNCHRONIZER_URI = "/self"（注意不是 "/"，写死会报 Invalid CSRF token）
    返回 dict(token=..., uri=...)
    """
    html = _get(session, "/self", referer=BASE + "/")
    m = re.search(r'<form[^>]*id=["\']reserveForm["\'][^>]*>(.*?)</form>', html, re.S)
    scope = m.group(1) if m else html

    def _field(name):
        mm = re.search(r'name=["\']%s["\'][^>]*value=["\']([^"\']*)["\']' % name, scope)
        if not mm:
            mm = re.search(r'value=["\']([^"\']*)["\'][^>]*name=["\']%s["\']' % name, scope)
        return mm.group(1) if mm else None

    token = _field("SYNCHRONIZER_TOKEN")
    uri = _field("SYNCHRONIZER_URI") or "/self"
    if not token:
        raise ApiError("未能获取 CSRF Token（可能登录态失效）")
    return {"token": token, "uri": uri}


def get_csrf_token(session):
    return get_reserve_form(session)["token"]


def _current_date_str():
    import datetime
    return datetime.date.today().strftime("%Y-%m-%d")


def _next_date_str():
    import datetime
    return (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")


class Seat:
    __slots__ = ("seat_id", "no", "status", "attrs")

    def __init__(self, seat_id, no, status, attrs):
        self.seat_id = seat_id        # int，如 1905
        self.no = no                  # str，官网显示的座位号（如 "1" / "002"）
        self.status = status          # "座位空闲" / "正在使用中" / 其他
        self.attrs = attrs            # set()，如 {"power","window"}

    @property
    def is_free(self):
        return self.status == "座位空闲"


class _SeatListParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.seats = []
        self._cur = None
        self._tag_stack = []
        self._in_dt = False
        self._in_dd = False

    def handle_starttag(self, tag, attrs):
        ad = dict(attrs)
        if tag == "li" and ad.get("id", "").startswith("seat_"):
            self._cur = {
                "seat_id": int(ad["id"].split("_", 1)[1]),
                "status": ad.get("title", ""),
                "attrs": set(),
            }
            cls = ad.get("class", "") or ""
            # class 实测取值：free_power=仅插座、free_both=插座+靠窗（可能还有 free_window=仅靠窗）
            if "power" in cls or "both" in cls:
                self._cur["attrs"].add("power")
            if "window" in cls or "both" in cls:
                self._cur["attrs"].add("window")
        elif self._cur is not None:
            if tag == "dt":
                self._in_dt = True
            elif tag == "dd":
                self._in_dd = True

    def handle_endtag(self, tag):
        if tag == "dt":
            self._in_dt = False
        elif tag == "dd":
            self._in_dd = False
        elif tag == "li" and self._cur is not None:
            self.seats.append(self._cur)
            self._cur = None

    def handle_data(self, data):
        if self._cur is not None:
            if self._in_dt:
                self._cur["no"] = data.strip()
            elif self._in_dd:
                self._cur["room"] = data.strip()


def get_rooms(session):
    """获取全馆可预约房间列表 [(room_id, name), ...]（ajaxGetRooms，实测）。

    实测返回：1 社科图书借阅室 / 2 自科图书借阅室 / 4 样本图书阅览室 /
              7 教材教参阅览专区 / 9 期刊报纸阅览室
    """
    html = _get(session, "/freeBook/ajaxGetRooms", {"id": "null"}, referer=BASE + "/self")
    rooms = []
    for m in re.finditer(r'<a[^>]*value=["\'](\d+)["\'][^>]*>([^<]{1,30})</a>', html):
        rooms.append((int(m.group(1)), m.group(2).strip()))
    return rooms


def search_seats(session, date=None, room=ROOM_JIAOCAI):
    """查询指定房间座位列表。date=None/空 查今天，"next" 查明天；room 为房间 ID。"""
    d = {"": _current_date_str(), "next": _next_date_str()}.get(date, date or "")
    params = {
        "onDate": d, "building": "null", "room": str(room),
        "hour": "null", "startMin": "null", "endMin": "null",
        "power": "null", "window": "null",
    }
    text = _get(session, "/freeBook/ajaxSearch", params)
    try:
        seat_html = json.loads(text).get("seatStr", "")
    except json.JSONDecodeError:
        raise ApiError("查询座位返回非 JSON（可能登录态失效）: " + text[:120])
    p = _SeatListParser()
    p.feed(seat_html)
    out = []
    for s in p.seats:
        out.append(Seat(s["seat_id"], s.get("no", ""), s.get("status", ""), s.get("attrs", set())))
    return out


class TimeSlots:
    """座位可约时段。starts: [(显示文本, time值)]；ends 由 ajaxGetEndTime 单独取。"""

    def __init__(self, seat_id, starts):
        self.seat_id = seat_id
        self.starts = starts


def _parse_time_links(html):
    """解析时段接口返回的 a 标签（显示文本 + time 属性值）。"""
    out = []
    for m in re.finditer(r'<a[^>]*time=["\']([^"\']+)["\'][^>]*>([^<]+)</a>', html):
        out.append((m.group(2).strip(), m.group(1).strip()))
    if not out:
        # 兜底：time 属性在后的写法
        for m in re.finditer(r'<a[^>]*>([^<]+)</a>', html):
            pass
    return out


def get_time_slots(session, seat_id, date=None):
    """点座位后获取可约开始时段。date=None 今天，"next" 明天。"""
    d = {"": _current_date_str(), "next": _next_date_str()}.get(date, date or "")
    html = _get(session, "/freeBook/ajaxGetTime", {"id": seat_id, "date": d})
    starts = _parse_time_links(html)
    return TimeSlots(seat_id, starts)


def get_end_times(session, seat_id, start_time_val, date=None):
    """根据已选开始时间获取可选结束时段。start_time_val 为 time 属性值。"""
    d = {"": _current_date_str(), "next": _next_date_str()}.get(date, date or "")
    html = _get(session, "/freeBook/ajaxGetEndTime",
                {"start": start_time_val, "seat": seat_id, "date": d})
    return _parse_time_links(html)


def _srv_error_msg(r, default):
    """从 /selfRes 等失败响应里提取服务端真实错误（alert/URL参数/关键词附近文本）。"""
    import re as _re
    from urllib.parse import unquote
    text = r.text if hasattr(r, "text") else str(r)
    m = _re.search(r"alert\(['\"]([^'\"]{4,150})", text)
    if m:
        return m.group(1).strip()
    m = _re.search(r'(?:error|errMsg|errMsg|message)["\']?\s*[:=]\s*["\']([^"\']{4,150})', text, _re.I)
    if m:
        return m.group(1).strip()
    m = _re.search(r'[?&](?:error|msg|message)=([^&]{4,150})', getattr(r, "url", "") or "")
    if m:
        return unquote(m.group(1)).strip()
    for kw in ("已被预约", "被占用", "冲突", "不能预约", "无法预约", "超出", "已满",
               "限制", "次数", "黑名单", "违约", "无效", "不存在", "已过", "重复"):
        i = text.find(kw)
        if i >= 0:
            seg = _re.sub(r"<[^>]+>", "", text[max(0, i - 50):i + 80]).strip()
            seg = _re.sub(r"\s+", " ", seg)
            if seg:
                return seg[:120]
    return default


def reserve(session, csrf, date, seat_id, start_val, end_val):
    """提交预约。date 为空串表示今天。

    csrf: dict(token, uri) —— 由 get_reserve_form() 获取，uri 必须与服务端一致（"/self"）
    返回 (ok: bool, message: str)。message 含成功凭证号或失败原因。
    """
    d = {"": _current_date_str(), "next": _next_date_str()}.get(date, date or "")
    if isinstance(csrf, dict):
        token, uri = csrf["token"], csrf.get("uri") or "/self"
    else:
        token, uri = csrf, "/self"
    data = {
        "SYNCHRONIZER_TOKEN": token,
        "SYNCHRONIZER_URI": uri,
        "date": d,
        "seat": seat_id,
        "start": start_val,
        "end": end_val,
        "authid": "-1",
    }
    r = _post_form(session, "/selfRes", data, referer=BASE + "/self")
    text = r.text
    if "Invalid CSRF" in text or ("csrf" in text.lower() and len(text) < 100):
        return False, "HARD_STOP|CSRF Token 校验失败（会话过期，请重新登录）"
    if _looks_like_login_page(text):
        return False, "SESSION_DEAD|登录态失效，请重新登录"
    if "系统已经为您预定好了座位" in text or "凭证号" in text:
        m = re.search(r"凭证号\s*[：:]\s*</?[^>]*>?\s*([\d\-]+)", text)
        voucher = m.group(1) if m else ""
        return True, "预约成功，凭证号 " + voucher
    if re.search(r"验证码|captcha", text, re.I):
        return False, "NEED_CAPTCHA|系统要求验证码，请去官网手动处理一次"
    if "预约次数" in text or "次数已用" in text or "3次" in text:
        return False, "HARD_STOP|" + _srv_error_msg(r, "今日预约次数已用完")
    if "黑名单" in text or "违约" in text:
        return False, "HARD_STOP|" + _srv_error_msg(r, "账号存在违约/黑名单限制")
    if "登录" in text and "login" in r.url.lower():
        return False, "SESSION_DEAD|登录态失效，请重新登录"
    # 其余失败：提取服务端真实错误展示给用户
    return False, "RETRYABLE|" + _srv_error_msg(r, "预约未成功（座位可能已被抢占或时段失效）")


def _extract_msg(text, default):
    m = re.search(r'(?:class=["\'](?:error|msg|message)["\'][^>]*>|alert\(["\'])([^"<)]{4,80})', text)
    return m.group(1).strip() if m else default


def get_history(session, days=7):
    """解析 /history?type=SEAT，自动翻页拉全记录，返回 (active_list, records, total, used_today)。

    days: 只保留最近 N 天的记录（None = 全部）。
    used_today: 今日已消耗预约次数（按记录创建时间判断，含已取消的）。
    """
    html = _get(session, "/history?type=SEAT", referer=BASE + "/self")
    blocks_html = [html]
    # 分页拉全（offset 从 1 开始，offset=-1 表示到底）
    offset = 1
    for _ in range(10):
        try:
            r = session.get(BASE + "/user/viewMoreHistory",
                            params={"offset": str(offset), "type": "SEAT"}, timeout=10,
                            headers={"Referer": BASE + "/history?type=SEAT",
                                     "X-Requested-With": "XMLHttpRequest"})
            data = r.json()
        except Exception:
            break
        if not data.get("resNum"):
            break
        blocks_html.append(data.get("resStr") or "")
        nxt = data.get("offset")
        if nxt is None or nxt == -1:
            break
        offset = nxt

    active, records = [], []
    for chunk in blocks_html:
        for b in re.split(r"<dl>", chunk)[1:]:
            b = b.split("</dl>")[0]
            m_t = re.search(r"<dt[^>]*>([^<]+)</dt>", b)
            m_a = re.search(r"href=[\"']/view\?id=(\d+)&amp;type=SEAT[\"'][^>]*>([^<]+)<", b)
            if not (m_t and m_a):
                continue
            time_txt = m_t.group(1).strip()
            bid = m_a.group(1)
            place = m_a.group(2).strip()
            status, is_active = "", False
            for am in re.finditer(r"<a(?![^>]*href=[\"']/view)([^>]*)>([^<]+)</a>", b):
                txt = am.group(2).strip()
                if not txt:
                    continue
                if "取消预约" in txt:
                    is_active = True
                    status = "已预约"
                elif not status:
                    status = txt
            item = {"id": bid, "time": time_txt, "place": place, "status": status}
            if any(x["id"] == bid for x in records):
                continue  # 分页重叠去重
            records.append(item)
            if is_active or status == "已预约":
                active.append(item)

    total = re.search(r"过去30天有(\d+)条预约记录", html)
    total_n = int(total.group(1)) if total else len(records)

    # 统计今日消耗次数：记录时间解析（今天 / 昨天 / YYYY-MM-DD）
    import datetime as _dt
    today = _dt.date.today()
    used_today = 0
    for r0 in records:
        # 注意：/history 的 dt 是"预约使用日期"，不是创建时间；
        # 今日次数按"预约日期为今天或更晚 + 今天提交"无法精确判断，
        # 采用保守口径：所有"使用日期 >= 今天"的记录视为今天创建的
        d = _parse_record_date(r0["time"], today)
        if d is not None and d >= today:
            used_today += 1

    # 按 days 过滤
    if days is not None:
        cutoff = today - _dt.timedelta(days=days)
        kept = []
        for r0 in records:
            d = _parse_record_date(r0["time"], today)
            if d is None or d >= cutoff:
                kept.append(r0)
        records = kept
    return active, records, total_n, used_today


def _parse_record_date(time_txt, today):
    """解析记录日期：'今天 12:00 -- 13:00' / '昨天 ...' / '2026-11-16 ...' → date。"""
    import datetime as _dt
    t = time_txt.strip()
    if t.startswith("今天"):
        return today
    if t.startswith("昨天"):
        return today - _dt.timedelta(days=1)
    if t.startswith("前天"):
        return today - _dt.timedelta(days=2)
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r"(\d{1,2})-(\d{1,2})", t)
    if m:
        try:
            return _dt.date(today.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return None


def cancel_booking(session, booking_id):
    """取消预约（接口 2026-11-17 实战实锤）。

    真实结构：/history 页每条生效预约内嵌独立表单
      <form action="/reservation/cancel" method="post" id="form_{id}">
        SYNCHRONIZER_TOKEN=<uuid>  SYNCHRONIZER_URI="/history"  id={id}
    每条预约的 token 各自独立，必须从该条记录的表单里取。
    返回 (ok, message)。
    """
    html = _get(session, "/history?type=SEAT", referer=BASE + "/self")
    # 找到 id 匹配的表单
    pattern = r'<form[^>]*action=["\']/reservation/cancel["\'][^>]*>(.*?)</form>'
    target = None
    for m in re.finditer(pattern, html, re.S):
        form_body = m.group(1)
        mid = re.search(r'name=["\']id["\'][^>]*value=["\'](\d+)["\']', form_body)
        if mid and mid.group(1) == str(booking_id):
            target = form_body
            break
    if target is None:
        return False, "未找到该预约的取消表单（可能已取消或已过期）"

    def _f(name):
        mm = re.search(r'name=["\']%s["\'][^>]*value=["\']([^"\']*)["\']' % name, target)
        return mm.group(1) if mm else ""

    data = {
        "SYNCHRONIZER_TOKEN": _f("SYNCHRONIZER_TOKEN"),
        "SYNCHRONIZER_URI": _f("SYNCHRONIZER_URI") or "/history",
        "id": str(booking_id),
    }
    r = _post_form(session, "/reservation/cancel", data, referer=BASE + "/history?type=SEAT")
    text = r.text
    if "Invalid CSRF" in text:
        return False, "CSRF Token 校验失败（会话过期，请重新登录）"
    # 校验：重新拉列表确认该条状态已变
    try:
        active, records, _, _ = get_history(session)
        if not any(str(a["id"]) == str(booking_id) for a in active):
            return True, "取消成功"
    except ApiError:
        pass
    if "已取消" in text and "取消预约" not in text:
        return True, "取消成功"
    return False, "取消失败（" + _extract_msg(text, "原因未知") + "）"
