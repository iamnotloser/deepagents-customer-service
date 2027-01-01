# 系统工具绑定与运行

本批把代码定义的 `httpclient`、`devtoolbox` 从管理目录接入智能体正式配置、个人草稿发布和实际 Deep Agents 调用。Java 基线为 `AgentService.validateSaveRequest / saveRelations`、`AdminAgentInstanceFactory.buildSystemTools`、`HttpClientTools` 与 `DevToolboxTools`，不表示整个项目已完成 Java 差分验收。

## 使用

1. 安装 `requirements.txt` 并执行 `alembic upgrade head` 后重启后端。新依赖包含 Windows 的 IANA 时区数据、带超时正则、cron、YAML 和受限 XML 解析库。
2. 在“智能体构建 → 系统工具”维护名称、描述、启停和备注。工具编码及可执行函数由代码固定，管理员不能上传 Python 或通过描述注册任意函数。
3. 在智能体正式编辑或个人草稿中选择系统工具；仅保存草稿不影响正式客服，发布会重新校验 ID。正式配置、发布快照及列表包含绑定信息。与 Java 一致，允许保存停用工具的关联，但停用组不注册给模型，也不能被旧工具对象继续调用；重新启用后下一轮可用。
4. 默认客服在下一次提问使用当前绑定。已有调用在配置版本变化、默认客服切换、登录撤销、转人工或出现更新客户消息后丢弃结果。已发送的远端写入不能撤销，此时标为待核实。
5. 系统工具页的“调用记录”分页显示操作、状态、智能体版本、客户和会话，仅 ADMIN 可查看。Java 后端继续使用原页面能力，不显示 Python 专属调用记录入口。

每轮合计最多 12 次系统工具调用，单次参数最多 64 KiB；给模型的结果超过 8000 字符时返回截断标识和原始长度。记录关联消息 ID，供后续精确关联证据链；不保存参数、URL、请求头、密钥、输入或结果正文。数据库审计失败不触发远端重试。目前是操作元数据记录，不是完整轨迹证据链，亦无审计写入必达保证。

## HTTP 请求工具

支持 `http_get`、`http_delete`、`http_post`、`http_post_form`、`http_put`，保留 Java 参数名 `url`、`header`、`body`、`params`。表单按 UTF-8 URL 编码。返回状态码、正文、Location 和错误；3xx 是终态，不自动访问下一跳。模型不会自动得到客户登录令牌、模型 API Key、主机环境凭据或代理凭据。

`SYSTEM_TOOL_HTTP_ALLOWED_HOSTS` 默认留空：仅允许全部 DNS 结果均为公网地址的主机。非空时只允许逗号分隔的精确主机或 `*.example.com` 子域后缀；显式列出的主机可以解析到私网或环回，链路本地、云元数据、组播、未指定及保留地址继续拒绝。名单针对主机而非某个 API 路径，不能替代远端接口的身份和数据归属授权。

URL 禁止用户信息、片段、反斜杠和控制字符。验证解析出的全部地址后，使用已验证的数值 IP 建连，保留原 Host 与 TLS SNI，使用系统默认 TLS 信任和主机名验证。没有自动重定向或环境代理。请求正文最多 64 KiB，响应最多 256 KiB，连接超时 2 秒、请求读写预算约 30 秒；DNS 解析使用系统解析器，不承诺 DNS 总耗时上限。

HTTP 组包含远端写操作；管理员绑定时应选择合适的智能体和主机范围，远端必须自行验证调用者并约束数据权限。该工具不等于平台内置退款执行，不注入内部审批凭据。工具说明要求用户明确请求才写入，目前尚无 Java 完整执行模式/审批闸门；不能把提示词要求当作独立的确认机制。

远端写请求无自动重试，同一轮相同操作和参数只尝试一次。网络失败或写入后的撤权标为 `UNCERTAIN`，需先核实远端结果。此保护只在当前轮内，不能提供跨消息、重启、实例或远端系统的持久化幂等，也不能保证未收到响应就未执行。

## 开发者工具箱

原版 24 个操作均提供对应名字和参数：

| 类别 | 操作 |
|---|---|
| JSON | `json_format`、`json_minify`、`json_validate`、`json_escape`、`json_unescape`、`json_unicode_decode` |
| 时间 | `timestamp_convert`，默认 Asia/Shanghai，支持秒/毫秒与 ISO 日期 |
| 编码与摘要 | Base64 / URL / Hex 编解码、`text_hash`（含 HMAC）、`uuid_generate` |
| 用户给定密钥的加解密 | `aes_encrypt`、`aes_decrypt`，CBC/ECB/CTR/GCM，参数与原版对应 |
| 正则与证书 | `regex_test`、`cert_parse`、`cert_match` |
| 调度与数据 | `cron_explain`、`jwt_decode`、`text_diff`、`data_convert` |

正则最长 4000 字符、约 200ms 执行预算、明细最多 100 条；返回下标使用 UTF-16 单元以兼容 Java。Python 与 Java 正则方言仍可能不同。文本比对每侧最多 1500 行，保留原文及 Java 行号字段；JSON 校验提供出错行列。XML 禁 DTD/外部实体，YAML 只读首文档，结构限定深度与节点数，XML 重复子元素保留最后项等类型损耗与原版说明一致。

cron 只接受六段（秒 分 时 日 月 周），日期和星期使用 AND 语义，并适配 Spring 的 `L-偏移`、`LW`、`nW`、`nL` 和 `#` 写法；最多推算 20 次，搜索最多 50 年。底层 [croniter 文档](https://pypi.org/project/croniter/6.2.4/) 说明其日期组合和搜索预算；本项目固定 `<7` 并加 Spring 方言适配。仍须针对实际调度中心和夏令时配置作差分验收。

证书解析检查有效期、SAN 和指纹，不验证整条 CA 信任链；配对比较用户提供私钥的公钥编码。JWT 输出明确区分未校验、有效、无效与不支持的签名算法，不用于系统登录授权。密钥、令牌或私钥若作为工具参数，会进入模型上下文；用户粘贴在聊天中的内容也会进入会话记录，因此工具描述不主动索取、不复述这些输入。系统工具审计本身不保存它们。

## 迁移、验证与差异

`e3a6c9f2b710` 新增智能体系统工具绑定 JSON，旧智能体回填空列表；新增独立执行记录表，保留既有模型、MCP、Skill 引用和会话。回退本迁移会移除系统工具绑定及其调用记录，先备份；多步回退可能已经撤销较新迁移后才被旧迁移的保护拒绝，应按步骤检查版本并恢复 schema。

- `tests/test_devtool_ops.py`：全部 24 个操作目录、格式/编码样例、AES 已知向量和模式往返、正则超时、证书/CSR/配对、JWT、cron 特殊日期、文本与受限格式转换。
- `tests/test_system_http.py`：本地真实 HTTP 服务验证五种操作、表单编码、响应截断、无重定向、DNS 固定及原 Host、内部/元数据/混合 DNS 拒绝、TLS 默认上下文与 SNI、禁止受保护头及自动重试。
- `tests/test_system_tool_runtime.py`：正式/草稿绑定、发布幂等、启停与撤权、身份伪造、消息过期、预算、审计不含正文、写入防重与晚撤权，以及真实 Deep Agents 工具执行。
- `tests/test_system_tool_migration.py`：SQLite 升降级保留已有 Skill 外键关联、默认指针及智能体版本。
- `python -m scripts.check_mysql_system_tool_bindings`：随机隔离 MySQL 库验证不同管理员发布竞争、运行绑定、实时停用、网络拒绝、审计和迁移；结束自动清理。既有 `check_mysql_skill_bindings` 继续回归大文件与回退保护。
- `admin-frontend/tests/e2e/python-admin-integration.e2e.ts`：真实隔离后端上的选择、发布、HTTP/本地执行、启停和记录查看；测试入口与模拟服务仅存在于测试进程。

未使用用户付费模型或外部业务 API。本批不包含开发者工具箱页面全部 Python HTTP 接口、完整执行模式审批、跨实例持久化写请求幂等、多租户、独立知识绑定及子智能体；这些继续列入总体对齐目标。

测试隔离改进见 [测试环境隔离](testing-isolation.md)。`/health` 另外核对应用表是否齐全；只有数据库连接成功但缺表时返回 503，并标记 `database=UP, schema=DOWN`，避免把残缺数据库误报为就绪。

最终验证：207 项后端用例分批全部通过（包含配置导入顺序、清理目标保护及缺表健康检查）；375 项后台单元测试、类型检查和生产构建通过；最终真实隔离 Python 浏览器联调通过，保留 Java 页面另外 2 项只读/窄屏回归通过。两份隔离 MySQL 脚本验证系统工具、Skill 关联、大文件、发布竞争和迁移保护；依赖检查通过。本机开发库已升级到 `e3a6c9f2b710`，开发后端健康、数据库连接和应用表检查均为 UP。完整回归后另以只读方式核对开发库原业务记录内容指纹，确认测试未改变开发数据。
