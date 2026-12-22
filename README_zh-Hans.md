# anti-fwd-spam

[English](README.md) | 简体中文

运行在 Cloudflare Workers 和 D1 上的 Telegram 群管理机器人：处理举报、拦截已登记来源 bot 和引流用户名、维护账号/贴纸黑名单，并可选用 GPT-6 Luna Decisions 判断模糊广告（含贴纸上的可读文字）。

## 适合谁

适合使用 Cloudflare Workers + D1 部署、可授予 bot 删除消息和限制成员权限、且在启用模型分类时接受第三方模型条款的 Telegram 群。

完整功能（含永久禁言）需要**超级群**。群主和管理员免受自动禁言和封禁；已确认的删除和封禁在 Telegram 中不可撤销。

## 它处理什么

| 场景 | 结果 |
| --- | --- |
| 名单内举报人回复垃圾消息并提及 bot | 封禁发送者、清理符合条件的索引历史并删除目标消息。 |
| 名单外成员提交有效回复举报 | 保存证据并进入外部审查队列；审查者判定 `spam` 后执行同等封禁与清理。 |
| 已登记来源 bot 的消息 | 删除当前消息，并对来源账号独立执行处置。 |
| 低历史成员或 bot 命中本地规则 / 贴纸名单 | 删除当前消息；超级群中禁言真人（bot 仅删消息）。 |
| 模型判为垃圾消息 | 删除当前消息；超级群中禁言真人（bot 仅删消息），不处罚被引用作者或 guest caller。 |
| 新成员昵称或简介含广告 | 发言前即永久封禁并删除入群通知。 |
| 消息编辑或网络临时失败 | 拦截过期任务，仅重试未完成步骤。 |

完整规则见[行为契约](docs/behavior.md)。

## 快速开始

1. 创建 Telegram bot 并设为测试超级群管理员（删除消息 + 限制成员）。
2. 准备 Git、`mise`、Cloudflare Workers 与 D1。
3. 按[部署设置](docs/setup.md)建库、迁移、配置 secrets、部署并注册 `/webhook`。

## 日常使用

- **举报垃圾消息：** 用 `REPORTER_IDS` 身份回复目标消息并提及 bot。
- **封禁新成员：** 回复超级群单人入群通知发送 `/ban`（`REPORTER_IDS` 同步写入跨群黑名单；名单外管理员仅限本群）。
- **私聊提交样本：** 配置 `REVIEW_SECRET` 后，名单内举报人将垃圾消息转发给 bot 私聊即可入队 `dm_sample`（不触发任何处罚）。
- **审查名单外举报：** 配置 `REVIEW_SECRET` 后，外部审查者（人工或 AI 智能体）通过 HTTPS 轮询 `/reviews/pending` 与 `/reviews/samples` 并提交判定，无需持有 bot token（见[运维手册](docs/operations.md#external-review-of-unlisted-reports)）。
- **登记来源、贴纸与用户名：** `/bs @source_bot`（登记来源并写入全局提及黑名单）、裸 `/bs` 回复（登记并举报直接/内联 bot 来源）、`/bs https://t.me/addstickers/<set_name>`。删除推广签名时还会自动为本群记录对应 bot 用户名。
- **解除误封/禁言：** 在受影响超级群发送 `/allow @username` 或 `/allow <账号 ID>`（`REPORTER_IDS` 同步移除账号和来源黑名单；名单外管理员仅恢复本群权限）。

未满 10 条自然过期合格消息的成员先经更严格的本地正则和用户名检查；达到门槛的成员改走模型分类（阈值 0.95，其余为 0.90；见[成员成熟度](docs/behavior.md#member-maturity)）。

## 可选的模型分类

配置任一受支持的 Luna 密钥（见[模型服务配置](docs/setup.md#optional-model-provider)）即可对符合条件的真人和 bot 消息进行语义分类，输入包含受限文本、选定资料与当前贴纸静图。警告、举报、分析、无效回答和拒答不会触发处罚。详见[模型分类](docs/behavior.md#model-classification)。

## 文档导航

- [部署设置](docs/setup.md) — bot、D1、secrets、webhook 与部署。
- [运维手册](docs/operations.md) — 举报、外部审查、误报恢复、SQL、排障与隐私。
- [行为契约](docs/behavior.md) — 权威路由、授权、本地/模型规则、重试与存储。
- [模型测试](docs/decision-checks.md) — 真实夹具测试流程。
- [贡献与维护](CONTRIBUTING.md) — 本地检查、模块边界与契约同步规则。

## 参与开发

修改行为前请阅读[贡献与维护](CONTRIBUTING.md)，保持契约、测试与 README 同步。
