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

## 7. P0 明确未提供

- 真实桌面控制（`--adapter` 只有 `mock`）；
- 文件读写、任意脚本、注册表、进程管理、窗口枚举以外的系统 API；
- 多任务并发。P0 单实例串行；并发任务模型在 P1 重新评估；
- 跨进程鉴权与审计日志持久化。
