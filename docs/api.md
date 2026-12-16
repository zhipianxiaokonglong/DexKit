# DexKit API 契约（P0）

- 版本：`contract_version = "1.0"`，`service_version = "0.1.0"`
- 传输：HTTP/1.1，JSON UTF-8，仅回环地址
- 基址：`http://127.0.0.1:<port>`
- 认证：P0 无。依赖回环绑定与启动器进程边界；跨进程鉴权见 `decisions.md`

## 1. 健康检查

`GET /v1/health`

```json
{
  "status": "ok",
  "service": "dexkit",
  "service_version": "0.1.0",
  "contract_version": "1.0",
  "adapter": {
    "ok": true,
    "adapter": "mock",
    "mock": true,
    "desktop_control": false
  }
}
```

`status` 为 `ok` 或 `degraded`。适配器自述 `ok: false` 时仍返回 HTTP 200，但
`status` 为 `degraded`，调用方应停止下发控制类工具。

## 2. 工具清单

`GET /v1/tools`

```json
{
  "contract_version": "1.0",
  "tools": [
    {
      "name": "screen.look",
      "description": "Read the active window as a text map of interactive elements. ...",
      "input_schema": {"type": "object", "additionalProperties": false, "properties": {}},
      "risk": "read",
      "requires_approval": false
    }
  ]
}
```

`risk` 取值：

| 值 | 含义 |
| --- | --- |
| `read` | 只观察，不改变桌面 |
| `control` | 改变焦点、输入、窗口或启动应用 |
| `destructive` | 不可逆或可能造成数据损失（P0 无此类工具） |

`requires_approval = true` 表示 Dounai 必须先取得用户确认。P0 仅 `app.launch`
标记为需要确认；Dounai 侧审批实现见总装层。

## 3. 调用工具

`POST /v1/tools/{name}`

正文必须是 JSON 对象。成功返回 HTTP 200：

```json
{
  "ok": true,
  "tool": "pointer.click",
  "contract_version": "1.0",
  "result": {"clicked": [100, 200], "button": "left", "clicks": 1}
}
```

失败返回 4xx/5xx：

```json
{
  "ok": false,
  "tool": "pointer.click",
  "contract_version": "1.0",
  "error": {"code": "invalid_argument", "message": "x must be a number."}
}
```

### 3.1 工具与参数

所有对象都禁止未知字段。数值坐标使用屏幕绝对坐标。

#### `screen.look`（read）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `query` | string | 否 | 0–200 字符，按元素标签/角色过滤 |
| `include_screenshot` | boolean | 否 | 默认 `false`；截图以 data URL 返回 |

结果：`active_window`、`text_map`、`elements[]`、`truncated`，可选 `screenshot`。
`elements[]` 至少含 `ref`、`role`、`label`、`bounds`。

#### `screen.focus`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `window` | string | 是 | 1–200 字符，窗口标题或应用名 |

#### `pointer.click`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `x` / `y` | number | 是 | -100000–100000 |
| `button` | string | 否 | `left` / `right` / `middle`，默认 `left` |
| `clicks` | integer | 否 | 1–3，默认 1 |

#### `pointer.drag`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `from` / `to` | object `{x, y}` | 是 | 各分量为 number |
| `button` | string | 否 | 同上 |
| `duration_ms` | integer | 否 | 100–5000 |

#### `pointer.scroll`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `x` / `y` | number | 是 | -100000–100000 |
| `delta_y` | integer | 是 | -10000–10000 |
| `delta_x` | integer | 否 | -10000–10000 |

#### `keyboard.type`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `text` | string | 是 | 1–4000 字符 |
| `interval_ms` | integer | 否 | 0–500 |

#### `keyboard.hotkey`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `keys` | string[] | 是 | 1–6 项，每项 1–32 字符，如 `["Ctrl","S"]` |

#### `app.launch`（control，requires_approval）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `target` | string | 是 | 1–500 字符，应用名或 http(s) URL |
| `args` | string[] | 否 | 最多 16 项，每项 ≤256 字符 |

#### `task.stop`（control）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `reason` | string | 否 | 0–200 字符 |

## 4. 取消任务

`POST /v1/tasks/cancel`

正文可省略或为 `{"reason": "..."}`。等价于 `task.stop`，但语义上由总装层或用户
触发；适配器必须释放仍按住的键与鼠标按钮。

## 5. 错误码

| HTTP | `error.code` | 说明 |
| --- | --- | --- |
| 400 | `invalid_body` | 正文不是 UTF-8 JSON |
| 400 | `invalid_arguments` | 参数不是对象 |
| 404 | `unknown_tool` | 工具不在白名单 |
| 404 | `not_found` | 路径不存在 |
| 405 | `method_not_allowed` | 方法不支持 |
| 411 | `missing_body` | 缺少 `Content-Length` |
| 413 | `body_too_large` / `arguments_too_large` / `screenshot_too_large` | 超限 |
| 422 | `invalid_argument` / `unknown_argument` | 类型、范围或未知字段 |
| 500 | `adapter_error` | 适配器异常，细节不回传 |
| 502 | `adapter_bad_response` | 适配器返回非对象 |

错误消息不得包含屏幕正文、文件路径、密钥或适配器堆栈。调用方不得依据
`message` 做程序判断，只使用 `code`。

## 6. 兼容性

- 新增工具、可选字段或错误码属于向后兼容变更；
- 删除/重命名工具、收紧已有参数、改变成功/失败信封属于破坏性变更；
- 破坏性变更必须提升 `contract_version`，并同步 Dounai 的
  `ComputerUsePort` 实现与测试。

## 7. 运行模式与适配器（P0/P1）

- `--adapter mock`（默认）：确定性假数据，不触碰真实桌面；`desktop_control=false`。
- `--adapter uacc`（T3，真实桌面）：通过本机 MCP stdio 子进程连接固定版本桌面助手；
  `GET /v1/health` 的 `adapter` 字段为 `{"adapter": "desktop", "mock": false, "desktop_control": true, ...}`，
  不向外暴露底层厂商名。只允许 9 个语义工具映射到精选的只读/操作助手工具，
  不暴露批量执行、浏览器 JS、剪贴板、绘画、后台任务等原始工具。
- `--readonly` 或环境变量 `DEXKIT_READONLY=1`：只读闸在服务层拦截一切非
  `screen.look` 工具（`task.stop`/取消仍可用以释放按键），被拒返回
  HTTP 403 `error.code = "readonly_mode"`；`screen.focus` 等动作不会触达适配器。

### 7.1 真实适配器映射（T3）

| 语义工具 | 助手工具 | 说明 |
| --- | --- | --- |
| `screen.look` | `get_screen_info`（可选 `screenshot`） | 返回文本地图；`include_screenshot=true` 时附加受大小限制的 data URL。Chromium 浏览器的助手扫描只返回窗口标题/浏览器气泡时，用本机 Windows UIA 读取前景窗口作为兜底（页面文本与交互元素） |
| `screen.focus` | `focus_window` | `window` → `title`；`桌面`/`desktop` 归一为 `Program Manager` |
| `pointer.click` | `click` | `clicks` → `count` |
| `pointer.drag` | `drag` | `from/to` → `start_x/start_y/end_x/end_y` |
| `pointer.scroll` | `scroll` | `delta_y/delta_x` → `direction` + `amount(1..10)` |
| `keyboard.type` | `type_text` | 仅传文本 |
| `keyboard.hotkey` | `hotkey` | keys 统一小写；`enter` 上线时归一为 `return`（主回车键） |
| `app.launch` | `launch_app` / `open_url` | http(s) 目标走 `open_url`，其余走 `launch_app`；常见显示名（Google Chrome→chrome、记事本→notepad、资源管理器→explorer、设置→ms-settings: 等）先归一为助手别名 |
| `task.stop` / 取消 | 终止助手子进程 + 释放按键 | 下次调用懒重启（启动阶段遇取消竞态自动重试一次，不重发动作）；不向助手发起新动作 |

### 7.2 新增错误码（T3）

| HTTP | `error.code` | 说明 |
| --- | --- | --- |
| 403 | `readonly_mode` | 只读模式拒绝所有动作工具 |
| 409 | `cancelled` | 用户接手/鼠标拉远被助手安全哨兵中止 |
| 502 | `action_failed` | 助手返回失败（不转发原始错误细节） |
| 503 | `adapter_unavailable` | 助手进程不可用/已退出（可重试重启） |
| 504 | `adapter_timeout` | 单次工具调用超时 |

### 7.3 开发机完整版 venv（T3）

- `D:\Program\DexKit\.venv`（Python 3.11、仓库内、`.gitignore` 已忽略）；
- 完整安装 `-e ".[uacc,dev]"`：固定 `uacc==1.1.0`（MIT），wheel SHA256
  `7e9516f00c0de117ab904c584d59b2c9e8506d283c1f4d4c88e8a6e53dd254a8`；
  不自动升级；`uacc` 只在适配器实现与文档中出现。
- 多任务/跨进程鉴权/审计仍不在 DexKit（由 Dounai 监督者负责）。
- 助手启动方式：固定 wheel 未改动；`uacc==1.1.0` 的 MCP server 在
  `click` / `type_text` / `hotkey` / `scroll` / `drag` 动作后会调用
  `invalidate_tree_cache()` 但模块未导入该名称，导致动作已执行却返回失败
  （`NameError`）。适配器以 `python -c` 引导脚本先绑定
  `uacc.core.accessibility.invalidate_tree_cache`，再调用助手 `main()`，
  不改 wheel，结果与错误码语义保持正确（动作成功返回 200）。
  `/v1/health` 仍报告 `pinned_version: 1.1.0` 与 `helper_tools: 68`。
- 其他助手行为兼容（不改 wheel）：
  - 助手自带 MouseSentinel 在它自己跨屏移动鼠标后会误置 `killed`，导致后续调用
    被 409 `cancelled` 阻塞约 5 秒；适配器收到 `killed` 时调用助手内部
    `acknowledge_user_override` 后重试一次同一动作（动作此前未执行），真实急停
    由 Dounai 监督者负责（中止时调用 DexKit `/v1/tasks/cancel`）。
  - `launch_app` 对未识别名称可能返回成功但未启动，因此增加常见应用名归一。
  - Chromium 浏览器页面文本不可见，`screen.look` 使用 Windows UIA 兜底。
