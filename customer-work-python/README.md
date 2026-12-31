# Customer Work Python：客服主流程开发版

本项目为独立 Python 实现，参考 `D:\AI_project\customer_work_clone` 的 Java 基线。当前为本机开发版，尚未达到 Java 全功能对齐，也不应直接用于生产或公开网络。

## 当前实现

- 保留原用户端 Vue 页面，并增加电脑宽屏导航；手机端沿用移动布局。
- 用户注册、登录、个人资料查看、令牌撤销与头像上传；头像仅支持 `png/jpg/jpeg/gif`、最大 2 MB。Java 基线未提供昵称、手机号等资料编辑端点，Python 与基线一致，未额外扩展。每位新注册用户获得一条明确标注为演示的订单。
- MySQL 持久化会话、消息与工单；支持用户级会话隔离、消息回执和重复消息标识。
- Deep Agents 连接 `.env` 配置的 OpenAI 兼容模型接口；订单与演示 FAQ 查询工具使用已认证用户身份。
- 用户可在智能客服聊天区点击“申请退款”填写草稿并确认发送，或直接提出“我要退款”等申请，随后进入多轮订单号与原因收集；支持取消申请，并只接受当前用户的订单。收齐后生成待审批单，会话消息与表单进度一起保存；用户可在办理进度中查询审批结果。单独表单接口对已存在的用户会话要求本人登录。
- 本机坐席工作台支持查看审批记录、通过和填写原因拒绝；通过前核对会话用户与订单归属，重复决策会被拒绝。未配置退款执行器时，放行后标记执行失败，并不触发实际退款。
- 用户主动转人工及关键词转人工；本机简易坐席工作台支持接单、回复、挂起、恢复、转回队列、提交完成，用户可确认解决；可查看工单事件与分页加载历史消息。
- 工作台工作概览显示当前工单队列和退款待审、执行失败数量，数据来自本地数据库，不代表完整运营后台。
- 消息级点赞/点踩，以及会话级 CSAT 邀请、查询、提交和汇总；汇总支持分区与毫秒时间窗，默认最近 7 天。
- 用户明确授权后，可以主动添加、查看、导出和删除 MySQL 长期记忆；预留 `MemoryStore` 接口，尚未接入 Mem0 或自动提取。
- 聊天附件上传（`POST /api/customer/attachment`）支持白名单与 10 MB 限制；文本/HTML 可提取内容并截断至 20,000 字符，PDF/Office/图片目前仅落盘并返回解析失败降级。
- Alembic 版本化数据库变更；Docker Compose 在独立本机端口启动 MySQL、Redis。

## 访问方式

- 用户端：http://127.0.0.1:5176
- 本机简易坐席工作台：http://127.0.0.1:18100/support
- API 文档：http://127.0.0.1:18100/docs
- 健康检查：http://127.0.0.1:18100/health

用户可自行注册。坐席工作台使用 `.env` 中的 `SUPPORT_TOKEN` 登录；该令牌是本机开发凭证，请勿传播。此工作台是单坐席联调用的临时页面，并非原 Java 运营后台的 Python 等价实现。

## 启动已有本地环境

在 PowerShell 中进入本项目目录，启动数据库：

```powershell
docker compose -p customer-work-python up -d
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_demo
```

另开一个终端启动后端：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 18100
```

再开一个终端启动用户前端：

```powershell
cd frontend
npm run dev -- --strictPort
```

数据库凭据在 `.mysql.env`，模型地址/名称/密钥和 JWT、坐席令牌在 `.env`；两者都被 `.gitignore` 排除。项目示例配置不包含真实凭据。不要把 `.env`、`.mysql.env` 或数据库导出提交到仓库。

## 现阶段限制

- AI 先完成一次 Deep Agent 调用，再通过 WebSocket 返回最终消息；**尚未实现真正的逐 token 流式输出**。
- 仅用单进程内存连接表推送坐席消息；重连以数据库消息为准，不支持多进程或多实例可靠推送。
- 当前坐席端是本机单令牌开发工作台；尚未接入原运营后台、真实账号角色、分配和完整工单状态机。
- 订单和 FAQ 是演示数据；退款意图目前只识别少量明确申请用语，未接入实际执行、打款、失败重试、物流和外部商城。FAQ 只是简单示例检索，并非完整 RAG。
- 长期记忆需要用户明确授权并手动添加；暂未实现对话自动提取、语义召回、过期清理、租户隔离或 Mem0。
- 真实 PDF/Office/图片 OCR 解析、评测、多租户、渠道、完整运营后台等仍未对齐；Redis 已启动，但目前主流程尚未使用。
- 模型 API 已通过基础对话和订单工具示例测试；不能据此保证所有模型、结构化输出及流式行为均兼容。
- 功能仅在本机/测试条件下验证，系统尚缺少生产部署所需的完整限流、后台 RBAC、监控和安全审计。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m scripts.check_mysql_concurrency
cd frontend
npm run build
```

`frontend/scripts/smoke.cjs` 使用本机 Chrome 运行真实模型调用及坐席流程，会产生模型 API 用量，并在隔离开发数据库中创建测试用户。前端项目当前 Node 22.12 能构建，但部分依赖提示需要更高 Node 版本；原项目推荐 Node 24.15 或更高的兼容版本。
