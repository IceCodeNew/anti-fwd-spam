# anti-fwd-spam

[English](README.md) · 简体中文

基于 Cloudflare Workers 与 D1 的 Telegram 超级群管理机器人。它支持成员举报，维护来源 bot、账号、贴纸与提及用户名黑名单，执行本地规则过滤，并可选用 GPT-6 Luna Decisions 对模糊消息、入群资料与含字贴纸进行语义分类。

## 日常使用

| 命令或操作 | 执行权限 | 效果 |
| --- | --- | --- |
| 回复消息并提及 `@<bot>` | 名单内举报人（`REPORTER_IDS`） | 封禁被举报发送者、清理符合条件的历史消息并删除目标消息。 |
| 回复消息并提及 `@<bot>` | 名单外成员 | 将举报入队等待外部审查，不立即处罚。 |
| `/bs @source_bot` | 名单内举报人 | 全局登记可解析来源，并将该用户名加入全局提及黑名单。 |
| 回复消息发送裸 `/bs` | 名单内举报人 | 登记目标的内联/直接 bot 来源或贴纸，并执行完整举报处置。 |
| `/bs https://t.me/addstickers/<set>` | 名单内举报人 | 将该贴纸包写入 D1 黑名单。 |
| 回复单人入群通知发送 `/ban` | 名单内举报人或超级群管理员 | 封禁该新成员并删除入群通知（仅名单内举报人写入跨群黑名单）。 |
| `/allow @username` 或 `/allow <id>` | 名单内举报人或超级群管理员 | 恢复账号在本群的权限（仅名单内举报人同步移除 D1 黑名单）。 |
| `/moo` 或 `/moo moo` … | 群成员（匿名管理员除外） | 回复一头牛，致敬 `apt moo`。 |
| 私聊转发垃圾消息给 bot | 任何人（已设 `REVIEW_SECRET`） | 现有规则或模型已拦截时回复说明并删除；否则入队不触发处罚的 `dm_sample` 供外部审查（名单外按不可信输入谨慎判断）。 |

自动过滤命中后会在超级群删除消息并永久禁言真人发送者（bot 仅删消息）；命中账号黑名单或入群广告的新成员会被封禁并清理符合条件的历史消息。已满 10 条自然过期合格消息的老成员跳过低历史正则与提及黑名单，改由模型判断。完整路由、权限、阈值与重试语义见[行为契约](docs/behavior.md)。

## 快速开始

先在测试超级群完成验证，再接入正式群组。

1. 通过 [@BotFather](https://t.me/BotFather) 创建 bot，并以管理员身份加入测试超级群（授予删除消息与限制成员权限）。
2. 安装 Git 和 [`mise`](https://mise.jdx.dev/getting-started.html)，准备 Cloudflare 账号。
3. 按[部署设置](docs/setup.md)创建 D1 数据库、执行迁移、配置 secrets、部署 Worker 并注册 `/webhook`。

### 可选能力

- **语义分类：** 配置 `MODEL_PROVIDERS` 中任一受支持的密钥（详见[模型服务配置](docs/setup.md#optional-model-provider)），即可使用 GPT-6 Luna Decisions 评估模糊正文、入群资料与含字贴纸。
- **外部审查接口：** 设置 `REVIEW_SECRET` 后，人工或 AI 审查者可通过 HTTPS 轮询待审队列、查看被举报的贴纸并提交判定，无需持有 `BOT_TOKEN`（详见[外部审查](docs/operations.md#external-review-of-unlisted-reports)）。

## 注意事项

- **运行平台：** 依赖 Cloudflare Workers 与 Cloudflare D1 数据库（`REPORTS`）。
- **群组权限：** 完整功能需要 Telegram **超级群**及删除、限制成员权限；普通群仅支持删除消息。
- **不可逆操作：** 已确认的删除与封禁在 Telegram 中无法撤销。群主与管理员免受自动处罚。
- **第三方模型数据：** 启用 Luna 服务后会按服务商的计费与隐私条款发送受限上下文和贴纸静图。

## 文档导航

| 文档 | 职责 |
| --- | --- |
| [部署设置](docs/setup.md) | Bot 配置、D1 迁移、secrets、模型服务、webhook 与部署步骤。 |
| [运维手册](docs/operations.md) | 外部审查冒烟测试、审查接口命令、误报恢复、D1 SQL 与排障。 |
| [行为契约](docs/behavior.md) | 权威路由、权限、本地与模型边界、重试及存储状态定义。 |
| [模型测试](docs/decision-checks.md) | 夹具规范与实时模型分类命令。 |
| [审查智能体提示词](docs/agent-review.md) | 无人值守 AI 审查的提示词与安全边界。 |

## 参与开发

本地验证门禁、模块职责与契约同步规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。
