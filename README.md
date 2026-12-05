<p align="center">
  <img src="logo.png" alt="Qoder Subscribe" width="200">
</p>

<h1 align="center">Qoder 订阅登录</h1>

<p align="center">
  在 AstrBot 中使用 Qoder（qoder.com）订阅账号对话，无需 API Key。
</p>

<p align="center">
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/version-0.1.0-2ADB5C?style=flat-square" alt="Version 0.1.0"></a>
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/actions/workflows/test.yml"><img src="https://img.shields.io/github/actions/workflow/status/wcqqq1214/astrbot_plugin_qoder_oauth/test.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=tests" alt="Tests"></a>
  <a href="https://github.com/AstrBotDevs/AstrBot"><img src="https://img.shields.io/badge/AstrBot-%E2%89%A54.30.3-0EA5E9?style=flat-square" alt="AstrBot ≥ 4.30.3"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-%E2%89%A53.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python ≥ 3.12"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-64748B?style=flat-square" alt="License: AGPL-3.0"></a>
</p>

<p align="center">
  <img src="https://count.getloli.com/get/@astrbot_plugin_qoder_oauth?theme=moebooru" alt="仓库访问计数">
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README_en.md">English</a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#添加模型">添加模型</a> ·
  <a href="#账号与额度管理">账号与额度</a> ·
  <a href="#错误提示">错误提示</a> ·
  <a href="#常用命令">常用命令</a> ·
  <a href="#插件设置">插件设置</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="#风险提示">风险提示</a>
</p>

---

使用 Qoder 国际站（qoder.com）订阅内置的额度，不消耗 API 余额。需要 **AstrBot 4.30.3+**、Python 3.12+ 和一个 Qoder 订阅账号。只支持 Qoder 国际站：Qoder CN、Qoder Teams、千问办公以及音频输入都不支持；图片输入可用。

> [!WARNING]
> 本插件通过 Qoder 官方客户端的私有接口使用订阅额度，并非官方公开的 API，可能违反 Qoder 的服务条款并导致账号被限制或封禁。请使用可承受损失的账号，详见[风险提示](#风险提示)。

## 快速开始

### 方式一：Personal Access Token（推荐）

1. 打开 [Qoder 集成页面](https://qoder.com/account/integrations)，创建一个 Personal Access Token（以 `pt-` 开头）。
2. 打开插件详情页 **Plugin Views → providers**，点击 **新增账号 → 个人访问令牌**，粘贴令牌并保存。
3. 在 AstrBot 模型配置中选择 **Qoder Subscribe** 添加模型，见[添加模型](#添加模型)。

### 方式二：浏览器设备授权（支持多账号）

1. 打开插件详情页 **Plugin Views → providers**，点击 **新增账号 → 浏览器授权**。
2. 在浏览器中打开页面给出的授权链接并确认登录。
3. 页面显示登录成功后，在 AstrBot 模型配置中添加模型。

管理员也可以在**私聊**中使用 `/qoder_login` 登录，见[常用命令](#常用命令)。

> [!IMPORTANT]
> 两种方式都支持添加多个独立账号，同一账号重复登录会更新已有记录，不会产生重复账号。令牌属于敏感凭据，只应在私聊或 Dashboard 中输入，不要在群聊中发送。登录成功后建议到 Qoder 集成页面删除该令牌。

## 添加模型

1. 在 AstrBot 的 **模型提供商** 页面中打开 **Qoder Subscribe**。
2. 点击 **获取模型列表**，插件会从 Qoder 读取账号可用的模型并显示在 **可用模型** 中，点击需要的模型即可添加。
3. 如需为单个模型指定账号，在模型配置的 **绑定账号** 中选择；留空则跟随默认账号。

模型 ID 就是 Qoder 显示的模型名（如 `MiniMax-M4`），插件负责把它换成 Qoder 内部的目录 key。

- **目录按账号读取**：每个账号各读各的模型目录。目录里没有的模型会被直接拒绝并提示重新获取模型列表，不会悄悄换成别的模型。
- **目录读取失败**：改用插件内置的模型列表（2026-12-05 抓取）。
- **路由档位**：`Ultimate`、`Fast`、`Efficient` 是 Qoder 内部按档位路由的条目，不是单个模型。
- **上下文窗口**：默认使用 Qoder 客户端的默认窗口（200K），请求放不下时才升到能容纳它的最小窗口（400K / 1M）。
- **采样参数**：`custom_extra_body` 中的 `temperature`、`top_p` 会发给 Qoder；`stop`、`top_k`、`seed` 等参数 Qoder 网关会忽略，插件不发送。

> [!NOTE]
> 经实测（2026-12-05）：Qoder 的对话接口不支持 PDF 与文件输入（内容块会被静默丢弃），也不会返回图片输出；输入只支持图片。

### 模型能力

下表是 Qoder 模型目录声明的能力（2026-12-05 读取），插件按每个模型自己的条目发送请求。

| 能力 | 支持情况 |
| --- | --- |
| 图片输入 | 所有模型都支持，图片以 `image_url` 内容块发送。 |
| 工具调用 | 所有模型都支持，使用 Qoder 原生的工具调用。 |
| 推理 | 除 `Fast`、`Efficient` 外，其余模型都提供思考档位。 |
| 上下文窗口 | 默认 200K，请求放不下时升到 400K 或 1M；`Efficient` 固定 200K。 |

## 账号与额度管理

所有账号均在 **Plugin Views → providers** 页面管理：

![Qoder 账号与额度管理页面](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/images/providers.jpg?raw=true)

- **查看额度**：点击账号行展开额度窗口，页面可见时每 30 秒自动刷新；窗口内会显示该账号最近一次请求消耗的 credits 及优惠前价格。
- **编辑与停用**：点击右侧齿轮可修改名称、切换路由、重新登录或移除账号；右侧开关用于启用或停用账号。
- **默认账号与模型绑定**：多账号时可在齿轮菜单中 **设为默认账号**；单个模型的账号在模型配置的 **绑定账号** 中选择。
- **自动回退**：将账号路由设为 **自动回退** 后，当前账号额度用尽、登录过期或网络临时故障时，会按列表顺序尝试其他已启用账号；一旦开始输出内容，当轮请求不再中途切换。

额度也可以通过 `/qoder_usage` 命令查询，见[常用命令](#常用命令)。

## 错误提示

| 情况 | 提示 | 插件行为 |
| --- | --- | --- |
| `401` 登录失效 | 请重新登录 | 先尝试刷新一次；刷新被拒绝时要求重新登录。 |
| `403` 套餐或账号不支持 | 当前账号或套餐可能不支持该模型 | 不重试，也不切换账号。 |
| `429` 额度窗口用尽 | 额度窗口已用尽，请等待重置或切换账号 | 标记账号冷却，冷却期间不再调用；自动回退时会尝试下一个账号。 |
| 模型不在目录中 | Qoder 的模型目录里没有该模型，请重新获取模型列表 | 不发送请求，也不切换账号。 |

优先识别 Qoder 的业务错误码：`10605` 表示排队或暂时繁忙，额度错误码表示额度耗尽，即使 HTTP 状态是 `403` 也不会误判为套餐不支持。流内错误同样处理；充值后查到可用额度会解除冷却。

## 常用命令

`/qoder_login` 仅限管理员使用。

| 命令 | 说明 |
| --- | --- |
| `/qoder_login pat <token>` | 在管理员私聊中使用 Personal Access Token 登录。 |
| `/qoder_login device` | 在管理员私聊中发起浏览器设备授权登录。 |
| `/qoder_login cancel` | 取消当前私聊中正在等待的登录。 |
| `/qoder_usage` | 查看当前模型绑定账号的剩余额度。 |

## 插件设置

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `chat_language` | `auto` | 命令回复与错误提示语言（`auto`、`zh-CN`、`en-US`、`ru-RU`、`ja-JP`）。 |

## 常见问题

### 需要配置代理？

可在 **Qoder Subscribe** 来源的 `proxy` 中填写代理。登录、额度查询与对话都会使用该代理。

### AstrBot 运行在 Docker 或远程服务器上？

两种登录方式都不需要在本机安装 Qoder 客户端。设备授权在浏览器中完成，服务器只需能访问 `qoder.com`、`openapi.qoder.sh` 与 `api3.qoder.sh`。

### 提示需要重新登录？

Qoder 的登录凭据会过期。插件会先使用刷新令牌续期，再尝试用已保存的 Personal Access Token 换取新的登录凭据；两者都不可用时，需要在账号页面重新登录。

### 为什么每个账号的设备标识不同？

插件在首次登录时为每个账号随机生成一个 UUID v4 设备标识并固定保存，与 Qoder 桌面客户端的设备标识规则一致。重新登录同一账号时沿用原标识。

## 风险提示

- **服务条款**：Qoder 的服务条款可能限制通过官方客户端以外的方式访问其服务。本插件使用官方客户端的私有接口，**可能违反这些条款**，并可能导致账号被限制、封禁或额度被清零。是否使用请自行评估，插件作者不对此承担任何责任。
- **适用范围**：仅建议在个人自托管环境中使用本人账号。请勿用于商业用途、共享账号或绕过地区限制。
- **稳定性**：接口并非公开 API，可能随时变更。Qoder 调整签名、令牌或接口后，插件可能需要更新才能继续工作。

## 安全与说明

- **凭据与备份**：账号凭据加密存储在 `data/cmd_config.json`，密钥位于 `data/plugin_data/astrbot_plugin_qoder_oauth/credential.key`（可用 `QODER_OAUTH_CREDENTIAL_KEY_FILE` 自定义路径）。备份或迁移时请一并保留密钥文件。
- **访问安全**：公网访问 AstrBot Dashboard 请使用 HTTPS、VPN 或 SSH 隧道。
- **数据流向**：对话内容会发送到 Qoder 的服务器，请勿发送敏感信息。

## 开发与许可证

测试与发布流程见[开发说明](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/development.md)，账号存储、路由规则与 WebUI 接口见[接口说明](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/provider-routing-api.md)。

协议层移植自 [CLIProxyAPI](https://github.com/ufec/CLIProxyAPI)（[router-for-me/CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 的 fork，MIT），部分实现参考了 [magpie 的 Qoder 插件](https://github.com/magpie-community/plugins)，详见 [NOTICE.md](NOTICE.md)。

本项目采用 [AGPL-3.0](LICENSE) 许可证。
