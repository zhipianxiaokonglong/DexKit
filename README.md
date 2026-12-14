# DexKit · 电脑操作模块

DexKit 是 Dounai 的「手」：它把电脑操作收敛成一组**语义工具**，通过本地 HTTP/JSON
暴露给总装层（Dounai），再由总装层交给模型规划。DexKit 不承载人格、提示词、模型路由
与语音合成。

当前为 **P0**：契约、服务骨架、确定性 mock 适配器与测试。P0 **不控制真实桌面**，
不安装 UACC，不向模型暴露任何未列入白名单的底层工具。

## 为什么不是「把桌面工具全透传」

通用桌面自动化库通常有几十个原始工具（任意脚本、文件读写、注册表、进程管理等）。
若直接透传给模型，等价于把整台电脑交给一次不可审计的生成结果。DexKit 的边界是：

- 只有 `src/dexkit/contract.py` 中列出的语义工具可达；
- 参数在服务端二次校验，未知字段直接拒绝；
- 适配器只能实现这些语义动作，不能扩展 HTTP 面；
- 危险程度与是否需要确认写在工具元数据里，供 Dounai 的审批层使用。

## 快速开始（P0 / mock）

```powershell
cd D:\Program\DexKit
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m dexkit --port 8104
```

另开终端：

```powershell
Invoke-RestMethod http://127.0.0.1:8104/v1/health
Invoke-RestMethod http://127.0.0.1:8104/v1/tools
Invoke-RestMethod -Method Post -ContentType application/json `
  -Body '{"x":100,"y":200}' http://127.0.0.1:8104/v1/tools/pointer.click
```

启动器会注入 `DOUNAI_PORT`；未显式传 `--port` 时优先使用该环境变量。服务只允许绑定
回环地址。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/v1/health` | 服务与适配器健康状态 |
| `GET` | `/v1/tools` | 语义工具清单（含 JSON Schema） |
| `POST` | `/v1/tools/{name}` | 调用一个语义工具，正文为参数对象 |
| `POST` | `/v1/tasks/cancel` | 停止当前任务并释放按键/鼠标 |

成功响应：

```json
{"ok": true, "tool": "pointer.click", "contract_version": "1.0", "result": {}}
```

失败响应：

```json
{"ok": false, "tool": "pointer.click", "contract_version": "1.0",
 "error": {"code": "invalid_argument", "message": "x must be a number."}}
```

详细字段与错误码见 [`docs/api.md`](docs/api.md)。

## 目录

```text
src/dexkit/
  contract.py       语义工具表、参数校验、响应信封（唯一真源）
  server.py         本地 HTTP/JSON 服务，无 Web 框架依赖
  __main__.py       入口；读取 DOUNAI_PORT，P0 只允许 mock
  adapters/
    base.py         适配器协议：health / observe / act / cancel
    mock.py         确定性假桌面，测试与联调用
docs/
  api.md            HTTP 契约
  decisions.md      P0 可回退默认值与待确认项
tests/              契约、服务与真实回环 HTTP 测试
```

## 安全与隐私

- 只绑定 `127.0.0.1` / `::1` / `localhost`；
- 请求体、参数与截图均有上限；
- 不记录请求正文与参数；
- 未知字段、未知工具、非对象正文直接拒绝；
- P0 的 mock 适配器不读取屏幕、不移动鼠标、不启动进程。

## 许可

GPL-3.0-or-later，见 `LICENSE`（与 Dounai 保持一致；正式口径待确认，见
`docs/decisions.md`）。
