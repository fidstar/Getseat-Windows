# Getseat · HZAU 图书馆座位辅助预约工具

一个 Windows 本地免安装桌面工具，用于华中农业大学图书馆座位的**自动预约**与**直接预约**。

- 每晚 22:00 自动抢次日座位（按星期配置独立方案）
- 直接预约：像官网一样查看座位表与空闲时段，点座位选时段直接预约
- 我的预约：查看生效预约并一键取消，近一周记录
- 系统托盘常驻挂机、三色运行日志、CSV 导出

> 本项目仅用于个人学习与效率提升，请遵守学校图书馆管理规定，控制请求频率，勿用于恶意抢占座位。

## 功能特性

| 模块 | 说明 |
|---|---|
| 统一认证登录 | 走学校 CAS（RSA 加密），支持记住密码 / 自动登录 |
| 自动预约 | 多星期多方案；座位邻近优先、时间前后偏移；严格/灵活两种模式；硬限制即停 |
| 直接预约 | 座位表三色状态、真实可约时段弹窗（先开始后结束）、成功/失败结果条 |
| 我的预约 | 生效预约取消（防呆确认）、近一周记录四色状态 |
| 运行日志 | 白/绿/红三色、时间戳、导出 CSV（UTF-8 BOM） |
| 体验 | 扁平华农绿风格、托盘常驻、单实例锁、DPI 适配 |

## 技术栈

- Python 3.12 + **pywebview**（WebView2 渲染本地 HTML 界面）
- **requests**（全部业务走 HTTP 直连，不嵌入浏览器自动化）
- **cryptography**（CAS 密码 RSA PKCS1v1.5 加密）
- **pystray + Pillow**（系统托盘）
- **PyInstaller**（onedir 打包，exe 与依赖分离）

## 目录结构

```
Getseat-test/
├── app/
│   ├── main.py          # 入口：窗口、托盘、JsApi 桥、单实例锁
│   ├── cas.py           # CAS 登录（RSA/表单/验证码分支）
│   ├── libseat_api.py   # 业务接口封装与解析
│   ├── grabber.py       # 抢座引擎（双模式/换座/时间偏移/重试）
│   ├── scheduler.py     # 22:00 定时挂机线程
│   ├── config.py        # 配置读写与迁移
│   └── web/             # 单文件界面（HTML/CSS/JS）+ 图标
├── run.py               # 启动入口（崩溃写 crash.log）
├── build.bat            # 一键打包脚本
├── workdocuments/       # 工程文档（架构/接口/功能/UI/打包/Trae 复刻指南）
└── .gitignore           # 排除 config.json（本地账号）与构建产物
```

## 运行

```cmd
pip install requests pywebview cryptography pystray pillow pyinstaller
cd Getseat-test
python run.py
```

首次启动显示登录页，输入学号密码（可勾选记住密码/自动登录）。

## 打包为 exe

```cmd
build.bat
```

或手动执行：

```cmd
python -m PyInstaller --onedir --noconsole --name Getseat ^
  --contents-directory stable ^
  --icon app\web\icon.ico ^
  --workpath build --distpath _out --specpath build ^
  --add-data "app\web;web" run.py
```

产物在 `_out\Getseat\`：`Getseat.exe` + `stable\`（依赖目录，需与 exe 放在一起）。
将两者移到项目根目录即可双击运行（`stable` 不要改名）。

## 工程文档

`workdocuments/` 内含完整复刻资料：

- `00-README.md` 总览
- `01-架构与模块.md`
- `02-接口协议规格.md`（CAS + 全部业务接口）
- `03-功能规格.md`
- `04-UI设计规格.md`（全部色值/尺寸/组件）
- `05-配置数据与状态机.md`
- `06-打包部署与图标.md`
- `07-Trae复刻实施指南.md`（分阶段实现提示词）

## 说明

- 本仓库不包含任何账号密码；`config.json` 已加入 `.gitignore`。
- 运行依赖系统自带的 WebView2（Windows 10/11 一般已预装）。
- 打包产物（exe/stable/构建缓存）不纳入版本库，体积较大，按上文自行构建。
