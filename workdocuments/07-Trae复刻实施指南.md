# 07 Trae 复刻实施指南

> 本文件是给 Trae 的“执行手册”：按阶段复制提示词给 Trae，每阶段完成并验收后再进入下一阶段。
> 目标：在 Trae 中从零复刻出与现有版本功能、界面一致的作品。

## 7.0 前置准备

1. Trae 新建项目，空目录。
2. 项目内建目录：`app\`、`app\web\`、`workdocuments\`（可把本套文档放进去）。
3. 安装依赖：
```cmd
pip install requests pywebview cryptography pystray pillow pyinstaller
```
4. 把 `02-接口协议规格.md`、`03-功能规格.md`、`04-UI设计规格.md` 放入项目，供 Trae 作为上下文。

> 每次给 Trae 下指令时，提醒它：“实现后必须运行语法检查（`python -m py_compile`），不得修改接口协议中的字段与格式”。

---

## Stage 0：骨架与配置模块

### 提示词（复制给 Trae）
```
在空项目中创建：
1. app/__init__.py
2. app/config.py：实现配置读写。
   - CONFIG_PATH：打包后为 exe 同级 config.json（sys.frozen 判断 os.path.dirname(sys.executable)），开发时为项目根。
   - DEFAULT 字段：student_id、password、remember_password、auto_login、remember_id、weekdays(列表)、plans(字典)。
   - load()：以 DEFAULT 为底合并；plans 只保留键在 ["一","二","三","四","五","六","日"] 的项；若原文件无 remember_password 但存在 student_id+password，则视为已记住密码。
   - save()：写 .tmp 后 os.replace 原子替换。
3. run.py：入口，顶层 try/except 把 traceback 写入 exe 同级 crash.log。
```

### 验收
- `python -c "from app import config; print(config.load())"` 输出完整默认结构。
- 手动改 config.json 加一个 `global` 键，load 后被过滤。

---

## Stage 1：CAS 登录

### 提示词
```
按 02-接口协议规格.md 第 2.1 章创建 app/cas.py，实现 login(session, student_id, password)：
- GET 登录页，只解析 <form id="fm1"> 内的 hidden 字段（页面有 fm9/fm1/fm2 三个表单，必须取 fm1）。
- GET /cas/jwt/publicKey 拿 PEM，用 cryptography 做 RSA PKCS1v1.5 加密，password = "__RSA__" + base64密文。
- POST 登录页（字段见文档 2.1.5），跟随重定向。
- 成功判定：urlparse(final_url).hostname == "libseat.hzau.edu.cn"（不能字符串包含判断）。
- 失败抛 CasLoginError，区分 需验证码/凭据错误/未知。
```

### 验收
写 `tests/test_cas.py`：用错误账号跑，期望停在 CAS 页且页面出现“账号或密码/不存在”（说明协议正确）。用正确账号跑，期望落在 libseat 首页。

---

## Stage 2：业务接口层

### 提示词
```
按 02-接口协议规格.md 第 2.2 章创建 app/libseat_api.py：
- _get() 统一检测登录页特征（cas/login、欢迎登录、统一身份认证、请输入学工号）并抛 ApiError("SESSION_DEAD|...")。
- get_rooms()、search_seats(date, room=7)、get_time_slots(seat_id,date)、get_end_times(seat_id,start,date)、
  reserve(csrf,date,seat_id,start,end)、get_history(days=7)（含 viewMoreHistory 翻页）、cancel_booking(booking_id)、
  get_reserve_form()（解析 reserveForm 的 SYNCHRONIZER_TOKEN 与 SYNCHRONIZER_URI，URI 必须原样传 "/self"）。
- 时段接口的 time 属性是分钟数字符串（如 1260），解析与匹配都按分钟数。
- reserve 失败返回带级别前缀：HARD_STOP| / RETRYABLE| / SESSION_DEAD| / NEED_CAPTCHA|。
- 其他：座位号去前导零按数字比较；记录解析按 <dl> 块（状态 a 标签、生效中块内有“取消预约”按钮）。
```

### 验收
写 `tests/test_api.py` 用真实账号依次执行：登录 → get_rooms → search_seats(今天) → get_time_slots(某空闲座位) → get_end_times → get_history。全部打印结果无异常。

---

## Stage 3：抢座引擎

### 提示词
```
按 03-功能规格.md 第 3.2.4~3.2.6 节创建 app/grabber.py：
- 工具函数：parse_hhmm、time_val_minutes、fmt_hhmm、seat_no_equal（数字比较）、neighbor_order（邻近优先）、build_start_candidates（偏好范围内 ±30min 交替）。
- run_grab(session, plan, log, progress, stop_flag)：主方案优先，接受其他方案时生成 座位×开始时间 候选；
  不接受：同一方案重试 5 次；接受：全部候选轮 4 遍；尝试间 0.5s、轮间 2s。
- _try_one：get_reserve_form（首次获取，成功后刷新）→ 拉时段匹配开始 → 拉结束匹配 → POST /selfRes。
- 错误分级：HARD_STOP/SESSION_DEAD/NEED_CAPTCHA 立即终止；其余继续。
```

### 验收
在 22:00–23:00 窗口用真实账号跑一次 `run_grab`（目标“明天”），确认能打印“预约成功，凭证号”；随后用取消接口清理。

---

## Stage 4：挂机调度

### 提示词
```
按 03-功能规格.md 第 3.2.3 节创建 app/scheduler.py：
- Watcher(threading.Thread)：分段睡眠到 22:00 前 3 秒；进入 22 点窗口执行一次；之后睡过 23:00 再到次日。
- _run_window：检查明天星期命中 → 已登录 → 方案有座位号；22:00 前 2 秒起每 0.35s 探针 search_seats("next") 最多 27s；
  调 grabber.run_grab；通过 on_event 回调推送 grab_start/grab_progress/grab_end。
- plan_for_tomorrow：取该星期方案，补 date_key="next" 与 room（默认 7）。
```

### 验收
把系统时间临时改到 21:59（或直接构造调用），确认日志输出“开抢…”与进度回调。

---

## Stage 5：UI 骨架与登录

### 提示词
```
按 04-UI设计规格.md 与 03-功能规格.md 第 3.1 章创建 app/web/index.html（原生 HTML/CSS/JS 单文件，无框架）：
1. 全局样式：颜色/字体/圆角/阴影严格按 04 文档；CSS 变量可自选，但数值必须一致。
2. 登录页：整窗覆盖（fixed inset 0，z-index 300，初始带 .show），大 logo + 标题 + 学号/密码 + “记住密码/自动登录”勾选 + 登录按钮 + 错误区 + 底部说明。
3. 主界面：头部（logo+标题+右侧徽标与问号，gap 5px）、左侧四项目录（自动预约/直接预约/我的预约/运行日志）、右侧分页。
4. 自动预约页：预定星期胶囊、每天方案页签、预约房间下拉、座位号、开始/结束时间显示框、模式单选（上下排列）、开关（接受不同座位/接受不同时间）、偏好时间段、主按钮、进度条、状态行。
5. JS 桥：等待 pywebviewready 或轮询 window.pywebview.api（最长 30 秒）；初始化读配置回填账号与勾选；显示登录页；auto_login 时自动登录。
```

### 验收
开发模式运行 `python run.py`：登录页可见；登录成功进入主界面；关闭窗口进托盘；托盘可恢复。

---

## Stage 6：直接预约 / 我的预约 / 日志

### 提示词
```
按 03-功能规格.md 第 3.3~3.5 节实现：
1. 直接预约页：进入自动刷新；日期（今天/明天）+ 房间下拉（146px）+ 刷新；座位网格（绿/黄/灰三态）；已选座位与时间段信息；“选择时间段”打开时间弹窗；“立即预约”按钮（未选时段时禁用）；结果条（成功绿/失败红）。
2. 时间弹窗：开始时间网格来自接口（direct_slots）；未选开始时结束区显示“请先选择开始时间”；选开始后异步拉 direct_ends；完成回填。
3. 我的预约页：生效卡片+取消（确认弹窗）+近一周记录四色；30 秒自动刷新。
4. 日志页：三色日志、导出 CSV（UTF-8 BOM）。
5. 时间窗校验：今天 06:00–22:00、明天 22:00–23:00、23:00 后关闭（前端+后端双校验）。
6. 会话失效：任意接口返回 dead → 回登录页并提示。
```

### 验收
登录后：直接预约页自动出座位表；点绿座选时段能预约成功（或显示服务端真实原因）；我的预约能看到记录；取消能用；日志可导出。

---

## Stage 7：托盘、单实例、图标

### 提示词
```
1. 托盘（pystray，后台线程）：关闭窗口拦截 → hide() 并 return False；托盘菜单“显示窗口/退出程序”；退出用 icon.stop(); os._exit(0)（禁止 window.destroy）。
2. 单实例锁：CreateMutexW("Getseat_SingleInstance_v2") + ctypes.get_last_error()==183 时 FindWindowW(标题)+ShowWindow(9)+SetForegroundWindow 唤醒已有窗口并 os._exit(0)。
3. 托盘 on_show 双保险：window.show() + Win32 FindWindowW/ShowWindow。
4. 图标：app/web/icon.html（512 品红底 + 同款 SVG）→ 截图 → Pillow 抠品红 → 多尺寸 icon.ico + icon.png。
5. 窗口标题“HZAU图书馆座位辅助预约工具”；DPI 感知 SetProcessDpiAwareness(2)。
```

### 验收
关窗后托盘图标存在且单击能恢复；重复双击 exe 只保留一个进程且窗口被唤到前台；托盘退出能彻底结束进程。

---

## Stage 8：打包

### 提示词
```
按 06-打包部署与图标.md 执行：
1. 清空 build 与 _out。
2. 设置 TMP/TEMP 指向项目内 tmp。
3. PyInstaller --onedir --noconsole --name Getseat --contents-directory stable --icon app\web\icon.ico --workpath build --distpath _out --specpath build --add-data "<绝对路径>\app\web;web" run.py
4. robocopy 镜像 stable、复制 exe 到根目录、删除 _out。
5. 校验 stable\web\index.html 与 app\web\index.html 的 MD5 一致，且包含关键标记（loginPage/timePickMask/ddToggle 等）。
6. taskkill 旧进程后启动 exe 验证。
```

### 验收
`Getseat-test\Getseat.exe` + `stable\` 结构完整；双击可运行；界面与开发模式一致。

---

## 7.9 复刻时最容易踩的坑（Trae 必须知道）

| 坑 | 说明 |
|---|---|
| fm1 表单 | CAS 页面三个表单，必须只解析 fm1 的 hidden，否则 _eventId 错、登录必失败 |
| RSA 前缀 | password 必须 `__RSA__` + base64(PKCS1v1.5 密文) |
| 落地判断 | 用 `urlparse().hostname`，不要字符串包含 |
| CSRF URI | 提交预约的 `SYNCHRONIZER_URI` 必须是 `/self`；写 `/` 返回 “Invalid CSRF token” |
| 取消 token | 每条预约有独立表单 token，必须从对应记录里取，不能复用页面级 token |
| time 属性 | 是分钟数字符串（1260），不是 HH:MM |
| 日期格式 | 只认 `YYYY-MM-DD`；其他格式静默回落今天 |
| 22 点前查明天 | 服务端会返回今天的数据，必须前端按时间拦截 |
| 座位号格式 | 不同房间补零规则不同，按数字比较 |
| 打包缓存 | 每次必须删 build 后全新打包，并用 MD5 校验 web 资源 |
| 旧进程 | 关窗缩托盘导致旧实例常驻，排查“界面没变”先杀进程看真实路径 |
| pywebview icon | `webview.start(icon=...)` 在 Windows 后端会崩，不要传 |
| 托盘退出 | 必须 `os._exit(0)`，禁止 window.destroy |

## 7.10 最终验收清单（比赛提交前）

- [ ] 登录页正常显示，记住密码/自动登录生效
- [ ] 登录成功后主界面可配置，徽标显示“已登录”
- [ ] 22:00 挂机：能在窗口内自动抢座并输出凭证号（或明确的失败原因）
- [ ] 直接预约：座位表颜色正确、时段为官网真实数据、可成功预约
- [ ] 我的预约：生效/历史展示正确，可取消
- [ ] 日志三色、可导出 CSV
- [ ] 关闭窗口进托盘，托盘可恢复/退出，单实例有效
- [ ] 打包产物结构正确（exe + stable），无 C 盘写入
