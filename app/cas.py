# -*- coding: utf-8 -*-
"""CAS 统一身份认证登录模块（智慧狮山 cas-paas.hzau.edu.cn）

2026-11-17 逆向确认的登录协议：
1. GET 登录页拿 execution 等 hidden 字段（Vue SPA，密码框是 hidden 由 JS 回填）
2. GET /cas/jwt/publicKey 拿 RSA-2048 公钥
3. password = "__RSA__" + base64(RSA-PKCS1v1.5(明文密码))
4. POST 表单（_eventId=submit）；验证码在失败 3 次内不要求（captchaSkipN=3）
5. MFA 双因子未启用；成功后 302 回 libseat.hzau.edu.cn 建立会话
"""
import base64
import re
from urllib.parse import urljoin

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding

CAS_BASE = "https://cas-paas.hzau.edu.cn"
CAS_LOGIN_URL = CAS_BASE + "/cas/login?service=http%3A%2F%2Flibseat.hzau.edu.cn%2Fcas"
CAS_PUBLIC_KEY_URL = CAS_BASE + "/cas/jwt/publicKey"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _parse_form(html):
    """提取账号密码表单（fm1）的全部 hidden 字段。

    页面里有 fm9（城市热点）/fm1（账号密码）/fm2（短信）多个表单，
    _eventId 各不相同，必须只取 fm1 的（其 _eventId=submit）。
    """
    m = re.search(r'<form[^>]*id=["\']fm1["\'][^>]*>(.*?)</form>', html, re.S)
    scope = m.group(1) if m else html
    fields = {}
    for m2 in re.finditer(r'<input[^>]+type=["\']hidden["\'][^>]*>', scope):
        tag = m2.group(0)
        name = re.search(r'name=["\']([^"\']+)["\']', tag)
        value = re.search(r'value=["\']([^"\']*)["\']', tag)
        if name:
            fields[name.group(1)] = value.group(1) if value else ""
    return fields


def _rsa_encrypt_password(pem_text, password):
    """JSEncrypt 兼容：RSA PKCS1v1.5 加密后 base64。"""
    key = serialization.load_pem_public_key(pem_text.encode())
    ct = key.encrypt(password.encode("utf-8"), padding.PKCS1v15())
    return base64.b64encode(ct).decode("ascii")


class CasLoginError(Exception):
    def __init__(self, message, need_captcha=False):
        super().__init__(message)
        self.need_captcha = need_captcha


def login(session, student_id, password):
    """在给定 requests 会话上完成 CAS 登录。

    成功后 session 携带 libseat 会话 Cookie，返回最终落地 URL。失败抛 CasLoginError。
    """
    session.headers["User-Agent"] = _USER_AGENT

    # 1. 登录页 + hidden 字段
    resp = session.get(CAS_LOGIN_URL, timeout=15)
    resp.raise_for_status()
    html = resp.text
    fields = _parse_form(html)
    if "execution" not in fields:
        if "libseat.hzau.edu.cn" in resp.url:
            return resp.url  # 已有会话直接落地
        raise CasLoginError("CAS 登录页结构异常：未找到 execution 字段")

    # 2. 公钥 + RSA 加密
    pk = session.get(CAS_PUBLIC_KEY_URL, timeout=15)
    pk.raise_for_status()
    try:
        encoded = _rsa_encrypt_password(pk.text.strip(), password)
    except Exception as e:
        raise CasLoginError("密码加密失败（公钥格式异常）：%r" % e)
    fields["password"] = "__RSA__" + encoded

    # 3. 账号与其余字段
    fields["username"] = student_id.strip()
    fields.setdefault("_eventId", "submit")
    fields.setdefault("captcha", "")
    fields.setdefault("failN", "-1")
    fields.setdefault("currentMenu", "1")
    fields.setdefault("mfaState", "")
    fields.setdefault("geolocation", "")
    fields.setdefault("fpVisitorId", "")
    fields.setdefault("drcomUsername", "")
    fields.setdefault("qrCodeKey", "")
    fields["rememberMe"] = "false"

    # 4. 提交（跟随 302 → libseat?ticket=... → 会话建立）
    resp2 = session.post(CAS_LOGIN_URL, data=fields, timeout=20, allow_redirects=True)
    final_url = resp2.url

    if "libseat.hzau.edu.cn" in final_url:
        return final_url

    text = resp2.text
    if re.search(r"验证码|captcha", text, re.I) and re.search(r"(请输入|错误|show)", text, re.I):
        raise CasLoginError("CAS 要求图片验证码（失败次数过多触发），请去官网手动登录一次后再试", need_captcha=True)
    m = re.search(r'(?:class=["\'](?:error|msg|message)[^"\']*["\'][^>]*>|swal\(|alert\()["\']?([^"<\')]{4,100})', text)
    if m:
        raise CasLoginError("登录失败：" + m.group(1).strip())
    if re.search(r"(用户名或密码|密码有误|账号或密码|不存在|credentials)", text, re.I):
        raise CasLoginError("登录失败：学号或密码可能不正确")
    raise CasLoginError("登录失败：未知原因（未跳转回预约系统），请检查账号密码或稍后再试")
