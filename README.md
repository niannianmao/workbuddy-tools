# WorkBuddy Tools

基于 `workbuddy-auto-signin` 扩展的 WorkBuddy 个人工具箱：提供 **悬浮窗多账号面板**、**WorkBuddy 客户端一键切号**、**凭据导出/导入复用** 以及 **免系统服务的内置定时自动签到**。

零第三方依赖，仅需本机 Python 3（标准库 + `tkinter`）。

---

## 核心功能

| 模块 | 说明 |
|---|---|
| **悬浮球面板** | 默认以透明圆形悬浮球置顶常驻（支持多屏自由拖拽），鼠标悬停（Hover）自动展开面板，移出自动收起 |
| **多账号管理** | 直接读取命令行 `signin.py bind` 已绑定的 `accounts/` 账号列表，支持卡片一键切号与批量导入/导出 |
| **内置自动签到** | 无需注册 Windows 任务计划程序或系统服务，打开悬浮窗即可按周期 + 跨天 00:05 自动签到与成长中心轮询 |
| **一键切号** | 自动备份当前凭据、关闭客户端、覆盖目标账号凭据并重启 WorkBuddy（区分国内版 CN / AI 版） |
| **无注销登新号** | 清除本地会话但不触发服务端注销，避免旧账号快照失效，方便快速采集多个账号 |
| **凭据导入/导出** | 支持原样导出 `.info`（保留加密信封，同系列客户端可复用）或解密导出明文 JSON（无客户端环境可复用） |
| **成长中心自动化** | 签到、领旅行礼物、派 Buddy、任务接取与领奖、补登、连登兑换、抽奖与开 Buddy 盲盒 |

---

## 快速开始

### 1. 启动悬浮窗（推荐）

Windows 直接双击根目录下的 **`start-panel.vbs`**（无黑框）或 **`start-panel.bat`**，也可以命令行运行：

```bash
python floating_panel.py
```

首次使用流程：
1. 启动后默认只显示一个 **圆形悬浮球**，自动读取 `accounts/` 下已通过命令行（`signin.py bind`）绑定的全部账号。
2. **点击圆球** 展开/收起内容面板（支持多显示器任意拖拽并记忆位置）。
3. 如需添加新账号，点 **「登新号(保旧快照)」** 登录新号后再点 **「绑定当前账号」**。
4. 之后即可随时在面板里 **一键切号**、**导入/导出凭据**，后台会按设定周期自动签到。

### 2. 命令行用法（CLI）

#### 多账号与客户端切号

```bash
python signin.py accounts                              # 查看已绑定账号列表
python signin.py bind <账号名> [--force]                # 绑定当前客户端登录的账号
python signin.py switch <账号名> [--no-restart]         # 一键切换 WorkBuddy 客户端到指定账号
python signin.py logout-local [--edition cn|ai]        # 无注销清除本地会话并重启客户端以登录新号
python signin.py use <账号名>                           # 仅切换脚本默认账号（不改动桌面端）
python signin.py unbind <账号名>                        # 解绑并删除快照
```

#### 凭据导出与导入复用（支持批量）

```bash
# 单账号原样导出 .info（保留加密信封，适合同系列客户端复用）
python signin.py export <账号名|current> --output ./work.info

# 单账号解密导出明文 JSON（含明文 accessToken，适合无客户端的 Linux/服务器复用，切勿泄露）
python signin.py export <账号名|current> --output ./work-plain.json --plaintext

# 批量导出全部已绑定账号为单个 JSON 包（加 --plaintext 导出明文包）
python signin.py export-all --output ./workbuddy-accounts-bundle.json [--plaintext]

# 导入单个凭据文件
python signin.py import <账号名> ./work.info [--force]

# 批量导入（支持多文件或批量导出的 bundle.json）
python signin.py import-batch ./workbuddy-accounts-bundle.json [--force]
```

#### 签到、每日活跃与调试

```bash
python signin.py auto                      # 全部已绑定账号依次签到 + 成长中心
python signin.py keepalive                 # 全部未活跃账号自动发 1 次轻量对话点亮今日活跃（deepseek-v4.1-flash）
python signin.py daily-all                 # 一次完成签到 + 今日活跃 + 成长中心
python signin.py auto --account <账号名>    # 仅执行指定账号
python signin.py auto --account current    # 仅执行客户端当前登录账号
python signin.py growth                    # 仅运行成长中心
python signin.py status                    # 仅查询签到状态
python signin.py doctor                    # 离线检查凭据格式与客户端解密能力
```

---

## 凭据与安全说明

- **本地凭据位置**：
  - Windows 国内版：`%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\workbuddy-desktop.info`
  - Windows AI 版：`%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\workbuddy-desktop-ai.info`
  - macOS：`~/Library/Application Support/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info`
  - Linux：`~/.local/share/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info`
- **多账号快照目录**：默认保存在项目目录下的 `accounts/`（已在 `.gitignore` 中忽略，切勿提交到仓库或公开同步）。
- **切号前备份**：每次执行 `switch` 或 `logout-local` 前，都会自动将替换前的客户端凭据备份到 `accounts/.last-client-backup.info`。
- **切勿在客户端内点「退出登录」**：在客户端内手动退出可能会使服务端吊销该账号的旧 Token，导致已保存的快照失效；添加新号请使用 `logout-local` 或悬浮窗的「登新号(保旧快照)」。

---

<details>
<summary>高级配置（环境变量与可选系统定时任务）</summary>

### 常用环境变量

| 环境变量 | 说明 |
|---|---|
| `WORKBUDDY_AUTH_FILE` | 手动指定客户端凭据文件路径 |
| `WORKBUDDY_ACCOUNTS_DIR` | 自定义多账号快照与悬浮窗配置存放目录（默认 `accounts/`） |
| `WORKBUDDY_EXE` | 手动指定 WorkBuddy 客户端可执行文件路径（5.12.1+ 为 `versions/<版本>/WorkBuddy-app.exe`） |
| `WORKBUDDY_SIGNIN_LOG` | `silent` 模式日志路径（默认 `signin.log`） |
| `WORKBUDDY_SERVERCHAN_SENDKEY` | 可选：配置 Server酱 Turbo / Server酱³ SendKey 接收推送通知 |
| `WORKBUDDY_BUDGET_SECONDS` | 单次运行的网络请求总时间预算（秒） |

### 可选：注册到系统定时任务（不启动悬浮窗也能后台跑）

- **Windows 任务计划程序**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
  # 卸载：
  powershell -ExecutionPolicy Bypass -File .\uninstall-windows.ps1
  ```
- **macOS launchd**：参考 `workbuddy-auto-signin.plist.example`。
- 仓库同时保留了上游的 `qoder_signin.py` 及其安装脚本，有需要可单独运行 `python qoder_signin.py doctor`。

</details>

---

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## License

MIT
