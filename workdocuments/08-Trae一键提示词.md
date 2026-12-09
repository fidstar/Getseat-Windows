# 08 Trae 一键提示词（最省力方案：参考现有实现重构）

> 用法：在 Trae 新项目里，把下面整段提示词粘贴给 Agent。它会让 Trae 先克隆公开仓库作为参考，再逐阶段重写实现，每阶段停下等你验收。

---

```
# 你的角色
你是我的编程搭档，在 Trae 中为我完成一个 Windows 桌面应用的构建。

# 项目目标
复刻一个「HZAU 图书馆座位辅助预约工具」：Python + pywebview（WebView2 渲染本地 HTML）+ requests（HTTP 直连学校系统）+ pystray（托盘）+ PyInstaller（打包 exe）。

# 参考源（先做这个）
1. 在项目目录执行：git clone https://gitee.com/xie-zhishen/Getseat.git reference
   （备用源：https://github.com/fidstar/Getseat）
2. 参考仓库结构：
   - reference/app/           参考源码（main.py、cas.py、libseat_api.py、grabber.py、scheduler.py、config.py、web/index.html）
   - reference/workdocuments/ 8 份工程文档（架构、接口、功能、UI、配置、打包、复刻指南）
   - reference/README.md      项目说明
3. 你的任务：在项目根目录（不要修改 reference/）重新实现一份等价产品。允许逐文件参考、重写并加入中文注释，但必须理解后落地，不允许把 reference 整目录直接复制过去。

# 绝对约束（违反任何一条即返工）
接口与协议：
- 一切以 reference/workdocuments/02-接口协议规格.md 为准，不得修改字段名、参数格式、判定逻辑。重点：
  * CAS 页面有三个表单，只能解析 fm1 的 hidden 字段，_eventId=submit；
  * password 字段 = "__RSA__" + base64(RSA-PKCS1v1.5(明文))，公钥 GET /cas/jwt/publicKey；
  * 登录成功判定用 urlparse(url).hostname == "libseat.hzau.edu.cn"，不能用字符串包含；
  * 提交预约 SYNCHRONIZER_URI 必须是 "/self"，写 "/" 会 Invalid CSRF token；
  * 时段接口 time 属性是分钟数字符串（如 1260），不是 HH:MM；
  * 日期参数只认 YYYY-MM-DD，其他格式服务端静默回落今天；
  * 取消预约必须从每条记录内嵌表单里取独立 token，不能复用页面级 token；
  * 会话失效 = 接口返回登录页 HTML，统一转 SESSION_DEAD 分级。

UI：
- 一切以 reference/workdocuments/04-UI设计规格.md 为准：颜色值、字号、尺寸、圆角、间距、组件结构不得改动。
- 不得增删页面、按钮、输入项；不得添加渐变、重阴影、额外动画（徽标 hover/active 动效除外）。
- 主色 #2E8B57；时间选择必须是弹窗面板（先选开始再选结束）；房间选择是内联自定义下拉（不是弹窗）；模式单选上下排列。

功能：
- 一切以 reference/workdocuments/03-功能规格.md 为准。重点：
  * 未登录显示整窗登录页，主界面无账号输入框；登录成功才进主界面；
  * 记住密码/自动登录勾选逻辑、退出登录时的保留/清空逻辑；
  * 自动预约时间窗：今天 06:00–22:00、明天 22:00–23:00、23:00 后全关；目标时段开始 08:00–21:30、结束 08:30–22:00；
  * 抢座双模式、邻近换座、时间前后偏移（30 分钟步进、限偏好范围）、重试次数、硬限制即停；
  * 挂机后配置区锁定；关闭窗口缩托盘；单实例锁；托盘退出必须 os._exit(0)。

数据与安全：
- 配置结构以 05-配置数据与状态机.md 为准；config.json 必须加入 .gitignore，绝不提交。
- 不得硬编码任何账号密码；日志不打印密码。
- 不得使用 Playwright/Selenium 等浏览器自动化实现业务；全部 requests 直连。
- 不得向 C 盘写文件；打包时 TMP/TEMP 指向项目内 tmp 目录。
- 请求频率克制：预开放探针 0.35s、尝试间隔 0.5s、轮次间隔 2s；遇到次数用完/黑名单立即终止。

# 工作流程（严格分阶段，每阶段结束停下等我验收，不要一口气做完）
Stage 0：项目骨架 + config.py + run.py（崩溃写 crash.log）
Stage 1：cas.py（CAS 登录）
Stage 2：libseat_api.py（9 个接口 + CSRF + 会话检测）
Stage 3：grabber.py（抢座引擎）
Stage 4：scheduler.py（22:00 挂机线程）
Stage 5：app/web/index.html 骨架 + 登录页 + 主界面布局
Stage 6：直接预约 / 我的预约 / 运行日志 / 时间弹窗 / 房间下拉
Stage 7：托盘 / 单实例 / 图标 / DPI
Stage 8：PyInstaller 打包 + 最终验收

每个阶段的要求：
1. 先读 reference 中对应模块的代码与文档章节，简述你的实现计划（5 行以内）；
2. 在新项目中写出实现，保持行为与参考一致；
3. 做完运行语法检查：Python 用 python -m py_compile，前端抽出 <script> 用 node --check；
4. 汇报：本阶段完成内容 / 与参考实现的差异（目标为无）/ 我该如何自测；
5. 停下等我确认，不要自动进入下一阶段。

# 各阶段验收标准（我会照这个测）
- Stage 0：python -c "from app import config; print(config.load())" 输出完整默认结构
- Stage 1：错误密码应停在 CAS 页提示账号错误；正确账号应落地 libseat 首页
- Stage 2：用真实账号依次调用 get_rooms / search_seats / get_time_slots / get_end_times / get_history 均正常
- Stage 3：在 22:00–23:00 窗口内跑一次真实预约，日志出现“预约成功，凭证号”，随后可取消
- Stage 5：启动显示登录页 → 登录成功进主界面 → 徽标显示“已登录”
- Stage 6：直接预约页自动加载座位表、点绿座位弹时间面板、预约结果条正确；取消预约可用；日志可导出 CSV
- Stage 7：关窗进托盘、再次双击 exe 唤醒已有窗口且只有一个进程、托盘退出能彻底结束
- Stage 8：产物为 Getseat.exe + stable\，stable\web\index.html 与 app\web\index.html 的 MD5 一致

# 交付要求
1. 完整可运行项目 + build.bat + README.md（结构照参考仓库）
2. 打包出 Getseat.exe 与 stable\（exe 在根目录，依赖收进 stable）
3. 每次提交信息清晰，便于证明使用 Trae 的开发过程

# 现在开始
只执行 Stage 0，完成后停下汇报，等我确认再继续。
```
