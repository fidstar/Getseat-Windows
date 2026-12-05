# HZAU 图书馆座位辅助预约工具 —— 工程文档总览

> 本文档集用于在 **Trae 平台** 从零复刻本项目。所有参数、接口、尺寸均来自已实机验证的实现，照文档实现即可得到一致效果。

## 0.1 文档索引

| 文件 | 内容 |
|---|---|
| `00-README.md` | 项目总览、技术栈、目录结构、快速开始 |
| `01-架构与模块.md` | 进程/线程模型、模块划分、数据流、依赖 |
| `02-接口协议规格.md` | CAS 登录协议 + 9 个业务接口的完整规格 |
| `03-功能规格.md` | 全部功能的行为、校验、边界与错误处理 |
| `04-UI设计规格.md` | 颜色/尺寸/字体/组件/动画/交互的全部精确参数 |
| `05-配置数据与状态机.md` | config.json 结构、字段、迁移规则、状态机 |
| `06-打包部署与图标.md` | PyInstaller 打包参数、目录结构、图标生成 |
| `07-Trae复刻实施指南.md` | 分阶段实现顺序 + 每阶段验收标准（给 Trae 用的执行手册） |

## 0.2 项目定位

Windows 本地免安装桌面工具（单窗口），用于：

1. **自动预约**：每晚 22:00 自动抢次日图书馆座位（按星期配置方案）
2. **直接预约**：像官网一样查看座位表与空闲时段，点座位选时段直接预约
3. **我的预约**：查看生效预约并一键取消、查看近一周记录
4. **运行日志**：三色日志、导出 CSV

目标系统：华中农业大学图书馆空间预约系统
- 业务站点：`http://libseat.hzau.edu.cn`（HTTP 明文）
- 认证：智慧狮山 CAS `https://cas-paas.hzau.edu.cn`
- 目标房间：教材教参阅览专区（room=7），可扩展到全馆 5 个房间

## 0.3 技术栈（复刻必须一致）

| 层 | 选型 | 说明 |
|---|---|---|
| 语言 | Python 3.12 | |
| 窗口/UI 渲染 | pywebview 6.x（WebView2/Edge 内核） | 加载本地 HTML；`http_server=True` |
| 网络 | requests（Session + Cookie） | 全部业务走 HTTP，**不嵌浏览器自动化** |
| 加密 | cryptography（RSA PKCS1v1.5） | CAS 密码加密 |
| 托盘 | pystray + Pillow | 关窗缩托盘继续挂机 |
| 打包 | PyInstaller（onedir + contents-directory） | 产出 exe + stable 依赖目录 |
| 前端 | 原生 HTML/CSS/JS（无框架） | 单文件 `app/web/index.html` |

依赖安装：
```cmd
pip install requests pywebview cryptography pystray pillow pyinstaller
```

## 0.4 目录结构（复刻目标）

```
Getseat-test\
├── Getseat.exe              ← 打包产物（根目录单独）
├── stable\                  ← 打包依赖 + web 资源（PyInstaller contents dir）
├── app\
│   ├── __init__.py
│   ├── main.py              ← 入口：窗口、托盘、JsApi 桥、单实例锁
│   ├── cas.py               ← CAS 登录（RSA/表单/错误分支）
│   ├── libseat_api.py       ← 9 个业务接口封装 + HTML/JSON 解析
│   ├── grabber.py           ← 抢座引擎（双模式/换座/时间偏移/重试）
│   ├── scheduler.py         ← 22:00 定时挂机线程
│   ├── config.py            ← 配置读写与迁移
│   └── web\
│       ├── index.html       ← 全部 UI + 前端逻辑（单文件）
│       ├── icon.ico         ← exe/窗口图标
│       ├── icon.png         ← 托盘图标
│       └── icon.html        ← 图标 SVG 渲染源（生成 ico 用）
├── run.py                   ← 启动入口（全局异常写 crash.log）
├── build.bat                ← 打包脚本
└── config.json              ← 运行时生成（exe 同级）
```

## 0.5 运行方式

开发运行：
```cmd
cd Getseat-test
python run.py
```

打包：
```cmd
python -m PyInstaller --onedir --noconsole --name Getseat ^
  --contents-directory stable ^
  --icon app\web\icon.ico ^
  --workpath build --distpath _out --specpath build ^
  --add-data "app\web;web" run.py
```
然后把 `_out\Getseat\Getseat.exe` 与 `_out\Getseat\stable` 移到根目录（详见 `06-打包部署与图标.md`）。

## 0.6 复刻验收（一句话）

双击 exe → 登录页出现 → 登录成功进主界面 → 自动预约页可配置星期/房间/座位/时段/模式 → 挂机 → 直接预约页可查座位并预约 → 我的预约可取消 → 关窗缩托盘 → 托盘可恢复/退出。

## 0.7 重要约束（写代码时必须遵守）

1. 所有产物（代码、缓存、日志、config）必须落在项目目录内，**禁止写 C 盘**；打包时设置 `TMP`/`TEMP` 指向项目内 `tmp\`。
2. 不对学校服务器做高频请求：轮询间隔 ≥300ms、重试有上限、硬限制即停。
3. 密码不打印日志；记住密码时也只在本地 config 存 base64。
4. 禁止使用浏览器自动化（Playwright/Selenium）实现业务，全部用 requests 直连 HTTP。
