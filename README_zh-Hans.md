# anti-fwd-spam

[English](README.md) · 简体中文

运行在 Cloudflare Workers 与 D1 上的 Telegram 群管理机器人。它处理成员举报、拦截已登记来源 bot 与引流用户名、维护账号和贴纸黑名单，并可选用 GPT-6 Luna Decisions 判断模糊广告与含文字贴纸。

## 部署前须知

部署前请确认环境满足以下条件：

- **运行环境：** 使用 Cloudflare Workers 托管、D1 存储数据。
- **群组权限：** 完整功能需要 Telegram **超级群**，并授予 bot 删除消息和限制成员的管理员权限。普通群仅支持删除消息，无法永久禁言。
- **不可逆操作：** 已确认的删除与封禁在 Telegram 中无法撤销。群主和管理员免受自动禁言与封禁。
- **可选模型服务：** 启用语义分类后，bot 会向第三方 Luna 服务商发送受限上下文与贴纸静图，需提前确认服务商的隐私与计费条款。

## 日常命令

| 命令 / 操作 | 执行权限 | 效果 |
| --- | --- | --- |
| 回复消息并提及 `@<bot>` | 名单内举报人（`REPORTER_IDS`） | 封禁被举报发送者、清理符合条件的索引历史并删除目标消息。 |
| 回复消息并提及 `@<bot>` | 名单外成员 | 保存证据并进入外部审查队列，不立即处罚。 |
| `/bs @source_bot` | 名单内举报人 | 全局登记该来源（可解析时）并将该用户名写入全局提及黑名单。 |
| 回复消息发送裸 `/bs` | 名单内举报人 | 登记目标的内联或直接 bot 来源（或贴纸）并按完整举报处置。 |
| `/bs https://t.me/addstickers/<set>` | 名单内举报人 | 在 D1 中登记该贴纸包。 |
| 回复单人入群通知发送 `/ban` | 名单内举报人或超级群管理员 | 立即封禁新成员并删除入群通知。仅名单内举报人写入跨群黑名单。 |
| `/allow @username` 或 `/allow <id>` | 名单内举报人或超级群管理员 | 恢复账号在本群的访问权限。仅名单内举报人同步移除账号与来源黑名单。 |
| 私聊转发垃圾消息给 bot | 名单内举报人（已设 `REVIEW_SECRET`） | 入队不触发处罚的 `dm_sample`，供规则学习使用。 |

## 处置规则一览

| 触发条件 | 处置结果 |
| --- | --- |
| 已登记来源 bot 的消息 | 删除当前消息，并对来源账号独立执行封禁与历史清理。 |
| 命中本地规则、提及黑名单或贴纸名单 | 删除消息并在超级群中禁言真人发送者（bot 仅删消息）。 |
| 模型判为垃圾（阈值 `0.90`；老成员 `0.95`） | 删除消息并在超级群中禁言真人发送者（bot 仅删消息）；不处罚被引用作者或 guest caller。 |
| 新成员昵称或简介含广告 | 发言前永久封禁该成员并删除入群通知。 |
| 消息被编辑或网络临时失败 | 拦截过期任务，仅重试未完成步骤。 |

未满 10 条自然过期合格消息的成员先经本地正则与提及黑名单检查；达到门槛的老成员改由模型判断。完整路由、权限与重试规则见[行为契约](docs/behavior.md)。

## 快速开始

先在测试超级群完成验证，再接入正式群组。

1. 通过 [@BotFather](https://t.me/BotFather) 创建 bot，并以管理员身份加入测试超级群（授予删除消息与限制成员权限）。
2. 安装 Git 和 [`mise`](https://mise.jdx.dev/getting-started.html)，准备 Cloudflare 账号。
3. 按[部署设置](docs/setup.md)创建 D1 数据库、执行迁移、配置 secrets、部署 Worker 并注册 `/webhook`。

## 可选能力

- **语义分类：** 配置任一受支持的 Luna 密钥（`EXPERIENTIAL_API_KEY`、`OPENAI_API_KEY`、`OPENROUTER_API_KEY` 或 `AI_GATEWAY_API_KEY`），即可对模糊消息、入群资料与含文字贴纸分类。详见[模型服务配置](docs/setup.md#optional-model-provider)。
- **外部审查队列：** 设置 `REVIEW_SECRET` 后，人工或 AI 审查者可通过 HTTPS 轮询 `/reviews/pending` 与 `/reviews/samples` 并提交判定，无需持有 bot token。详见[外部审查](docs/operations.md#external-review-of-unlisted-reports)。

## 文档导航

| 文档 | 职责 |
| --- | --- |
| [部署设置](docs/setup.md) | Bot 权限、D1 数据库、secrets、模型服务、webhook 与部署步骤。 |
| [运维手册](docs/operations.md) | 外部审查冒烟测试、手动审查接口、误报恢复、D1 SQL 与排障。 |
| [行为契约](docs/behavior.md) | 权威路由、权限、本地与模型规则、重试及存储状态定义。 |
| [模型测试](docs/decision-checks.md) | 夹具规范与实时模型分类验证命令。 |
| [审查智能体提示词](docs/agent-review.md) | 无人值守 AI 审查的提示词与安全边界。 |

## 参与开发

提交 PR 前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)，了解本地检查门禁、模块边界与契约同步规范。
