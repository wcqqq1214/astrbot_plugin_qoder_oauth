# Changelog

## [Unreleased]

### 新增

- 支持图片输入：图片以 `image_url` 内容块发给 Qoder，本地路径与 http 地址由 AstrBot 解析为 data URL，历史消息中的图片也会保留。音频输入仍不支持。

### 变更

- 请求按模型目录声明每个模型的能力：上下文窗口、思考档位与开关、视觉与推理标记，不再对所有模型写死 200K 上下文和 medium 思考档；`custom_extra_body` 可覆盖 `context_length`。

### 修复

- 修复长对话请求编码阻塞事件循环，保持 Qoder 线缆格式不变。
- 首次登录自动设置默认账号；设备授权重复登录更新已有账号，并支持非 ASCII Dashboard 用户名。
- 修复与 OpenAI OAuth 插件共存时的热重载配置保护与模型账号选择器冲突。
- 正确处理 SSE 内错误及 Qoder 排队、额度业务码；空元数据块不再禁用重试。
- 恢复模型目录故障时的默认模型调用，并在查到恢复的额度后解除冷却。

### Added

- Image input: images are sent to Qoder as `image_url` content blocks, with AstrBot resolving local paths and http addresses to data URLs, and images in the conversation history are kept. Audio input is still unsupported.

### Changed

- Declare each model's own capabilities from the catalogue: context window, thinking effort and switch, vision and reasoning flags, instead of a fixed 200K context and medium effort for every model; `custom_extra_body` can override `context_length`.

### Fixed

- Prevent long-conversation request encoding from blocking the event loop without changing Qoder's wire format.
- Select the first signed-in account as default, update existing accounts on repeated device sign-in, and support non-ASCII dashboard usernames.
- Preserve configuration guards and account selectors when reloading alongside the OpenAI OAuth plugin.
- Handle SSE errors and Qoder's queue/quota codes; metadata-only chunks no longer disable retries.
- Keep the default model usable during catalogue failures and clear cooldowns when fresh quota shows available credits.

## [v0.1.0] - 2026-12-04

### 新增

- 首个版本：使用 Qoder 国际站（qoder.com）订阅账号在 AstrBot 中对话，无需 API Key。
- 两种登录方式：Personal Access Token 交换、浏览器设备授权（PKCE）。可在 Plugin Views → providers 页面登录，也可在管理员私聊中使用 `/qoder_login`。
- 多账号存储与切换：账号凭据加密保存在 AstrBot 配置中，密钥位于插件数据目录；支持默认账号、模型绑定账号与自动回退。
- 登录过期自动刷新：先使用刷新令牌，再使用已保存的 Personal Access Token；两者都不可用时提示重新登录。
- 服务端动态模型列表、流式对话与工具调用。
- 额度查询：`/qoder_usage` 命令与账号页面的额度窗口。
- 按状态码区分错误提示：`401` 提示重新登录，`403` 提示套餐或账号不支持，`429` 提示额度窗口已用尽并让账号进入冷却。
- 命令回复与错误提示支持中文、英文、俄文、日文。

### Added

- First release: chat in AstrBot with a Qoder international-site (qoder.com) subscription account, without an API key.
- Two sign-in methods: Personal Access Token exchange and browser device authorization (PKCE), available on the Plugin Views → providers page and through `/qoder_login` in an administrator's private chat.
- Multi-account storage and switching: credentials are sealed in the AstrBot configuration with a key kept in the plugin data directory; supports a default account, per-model account binding and automatic fallback.
- Automatic renewal of expired logins: the refresh token first, then the saved Personal Access Token; when neither works, the plugin asks you to sign in again.
- Server-side model list, streaming chat and tool calls.
- Quota queries: the `/qoder_usage` command and the quota panel on the account page.
- Error messages split by status code: `401` asks for a new sign-in, `403` reports that the plan or account may not support the model, `429` reports that the quota window is used up and cools the account down.
- Command replies and error messages in Chinese, English, Russian and Japanese.
