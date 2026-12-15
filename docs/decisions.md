# DexKit P0 决策记录

状态：**P0 临时默认**。除已实现的契约外，下列条目均为可回退默认，等待用户拍板后
才写入正式架构文档。本轮没有提交、推送、安装 UACC 或改动启动器。

## 1. 已确定的边界（来自路线文档）

| 编号 | 决定 | 状态 |
| --- | --- | --- |
| B-1 | Dounai 是总装层；DexKit 只提供电脑操作能力 | 已定 |
| B-2 | 不把 UACC 原始工具裸透传给模型，只暴露语义白名单 | 已定 |
| B-3 | P0 不安装/不调用 UACC，不进行真实桌面控制 | 已定 |
| B-4 | P0 不改 launcher、不改旧文档口径 | 已定 |

## 2. P0 临时默认

| 编号 | 主题 | 临时默认 | 回退成本 |
| --- | --- | --- | --- |
| D-1 | 默认分支 | `dev`（与 Dounai / OmniNexus 现状一致） | 低：改分支名 |
| D-2 | 许可证 | GPL-3.0-or-later（复制 Dounai 的 `LICENSE`） | 低：替换 `LICENSE` 与 `pyproject.toml`；**若 P1 引入的 UACC 许可证不兼容，此项必须重审** |
| D-3 | `module_id` | `local/dexkit` | 低：仅 manifest 与启动器注册 |
| D-4 | 端口 | 不占规范端口；作为 `auxiliary` 由启动器分配 `18101+` 备用端口，运行时读 `DOUNAI_PORT` | 低：改 manifest |
| D-5 | Python 运行时 | `runtime.deps.kind = pyproject`，`venv = {instance_venv}`，`python >=3.11,<3.14` | 中：若启动器要求 lock，需改 `uv_lock` |
| D-6 | 服务形态 | 纯标准库 `ThreadingHTTPServer`，无 FastAPI/uvicorn 依赖 | 中：可换 ASGI，但契约不变 |
| D-7 | 鉴权 | P0 无 token，仅绑定回环地址 | 中：P1 真实控制前需评估 |
| D-8 | 并发 | 单实例、请求串行语义；同进程多线程仅用于健康检查 | 中：P1 任务队列 |
| D-9 | 危险动作默认 | 仅 `app.launch` 标记 `requires_approval`；P0 无 `destructive` 工具 | 低：改工具元数据，需同步 Dounai 审批 |
| D-10 | 契约版本 | `contract_version = "1.0"`，`service_version = "0.1.0"` | 低 |

## 3. 待用户确认（原文档 §12）

以下条目**尚未定稿**，本轮实现只采用可回退默认，不把它们写成最终口径：

1. **默认分支与许可证**：DexKit 是否与 Dounai 一样用 `dev` + GPL-3.0-or-later？
   P1 的 UACC 许可证是否允许该组合？
2. **模块身份与端口**：`module_id` 是否用 `local/dexkit`？是否接受 `auxiliary`
   动态备用端口，而不申请新的数据面角色？
3. **venv 形态**：启动器按 `pyproject` 安装，还是要求仓库内 `uv.lock` /
   `requirements.txt`？P1 可选依赖 `uacc` 如何进入实例 venv？
4. **Dounai `docs/architecture.md` 口径**：§1「组装层不做 X」需要增加
   「电脑操作由 DexKit 辅助模块承担」的正式措辞，但措辞需用户确认后才能改。
5. **危险动作默认策略**：`app.launch` 是否必须确认？`keyboard.type` 输入密码
   类文本、点击系统安全对话框、关闭未保存文档等场景，默认拒绝还是默认确认？
6. **审计与隐私**：是否持久化工具调用审计（不含屏幕正文/参数）？保留多久？
   截图是否允许落盘？P0 全部不落盘。
7. **真实适配器路线**：P1 直接用 UACC，还是先做最小的 Windows UI Automation
   适配器再评估 UACC？UACC 的 68 个工具如何映射到本契约的 9 个语义工具？

## 4. P0 验收对照

| 验收项 | 实现 | 证据 |
| --- | --- | --- |
| DexKit 骨架 | `src/dexkit`、`pyproject.toml`、`manifest.json` | 本仓库 |
| `GET /v1/health` | `server.py` + `DexKitService.health` | `tests/test_http.py` |
| 语义工具 schema | `contract.py` 的 `TOOLS` 与 `validate_arguments` | `tests/test_contract.py` |
| mock 适配器 | `adapters/mock.py`，不触碰真实桌面 | `tests/test_server.py` |
| Dounai 规划→执行→回复→播报 | Dounai `AgentLoop` + 真实 `DexKitComputerPort` | Dounai `tests/computer.test.ts` |
| 现有测试不回归 | 未改既有行为，只做增量 | 全量测试输出 |

## 5. 本轮不做

- 不执行 `git commit` / `git push`；
- 不安装、不调用 UACC；
- 不修改 `Dounai_launcher`；
- 不改 `Dounai/docs/architecture.md` 的既有原则；
- 不做真实鼠标、键盘、窗口或文件操作。

## 6. T3 真实适配器决策（2026-12-15）

- 适配器：新增 `src/dexkit/adapters/mcp_client.py`（纯标准库 MCP stdio JSON-RPC 客户端：
  握手、最小环境变量、超时、进程退出归一化、懒重启、cancel 杀进程）；
  `src/dexkit/adapters/uacc.py`（9 语义工具 → 精选助手工具映射、错误码归一化、
  取消杀进程并释放按键）；`src/dexkit/readonly.py`（只读闸，服务层拒绝非
  `screen.look` 动作，`task.stop`/取消仍可用）。
- 对外健康字段使用 `adapter: "desktop"`，不把厂商名写入对外契约/错误消息/日志；
  `uacc` 只出现在适配器实现与 docs。
- 真实助手固定 `uacc==1.1.0`，wheel SHA256
  `7e9516f00c0de117ab904c584d59b2c9e8506d283c1f4d4c88e8a6e53dd254a8`（已用本地
  wheel 核对一致），MIT；开发机完整版 venv 位于 `D:\Program\DexKit\.venv`（已加入
  `.gitignore`），不自动升级。
- `--adapter` 支持 `mock`（默认）/`uacc`；`--readonly` 或 `DEXKIT_READONLY=1` 开启
  只读闸。
- 真实桌面操作仍需用户在电脑前明确确认后另行验收（T3 验收中的真实读屏/聚焦/
  记事本输入未由 AI 自动执行）。
