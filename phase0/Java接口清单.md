# Java 版本接口清单

由本地运行的 Java 服务 OpenAPI 自动生成；WebSocket、渠道、未暴露接口和业务行为需另行核对。

## 客服服务：97 个 HTTP 接口

| 方法 | 路径 | 说明 | operationId |
|---|---|---|---|
| GET | /api/customer/agent/after-sales/approvals | 退款审批分页 | approvals |
| POST | /api/customer/agent/after-sales/approvals/{id}/approve | 通过退款审批 | approve_1 |
| POST | /api/customer/agent/after-sales/approvals/{id}/confirm-execution | 登记退款已付出 | confirmExecution |
| POST | /api/customer/agent/after-sales/approvals/{id}/deny | 拒绝退款审批 | deny_1 |
| POST | /api/customer/agent/after-sales/approvals/{id}/sync | 重新同步售后工单 | syncWriteBack |
| GET | /api/customer/agent/after-sales/invoices | 发票申请分页 | invoices |
| POST | /api/customer/agent/after-sales/invoices/{id}/issue | 登记发票已开具 | issueInvoice |
| POST | /api/customer/agent/after-sales/invoices/{id}/reject | 驳回发票申请 | rejectInvoice |
| GET | /api/customer/agent/after-sales/requests | 售后申请分页 | requests |
| POST | /api/customer/agent/after-sales/requests/{refundNo}/approve | 通过售后申请 | approveRequest |
| POST | /api/customer/agent/after-sales/requests/{refundNo}/complete | 登记售后申请已完成 | completeRequest |
| POST | /api/customer/agent/after-sales/requests/{refundNo}/deny | 拒绝售后申请 | denyRequest |
| GET | /api/customer/agent/after-sales/summary | 待办数量 | summary_2 |
| GET | /api/customer/agent/orders | 订单分页 | page |
| GET | /api/customer/agent/orders/{orderId} | 订单详情 | detail_2 |
| POST | /api/customer/agent/orders/{orderId}/cancel | 取消订单 | cancel |
| POST | /api/customer/agent/orders/{orderId}/modify-address | 修改收货地址 | modifyAddress |
| GET | /api/customer/agent/tickets | 工单队列 | listTickets_1 |
| GET | /api/customer/agent/tickets/{id} | 工单详情 | getTicket_1 |
| GET | /api/customer/agent/tickets/{id}/assist |  | assist_1 |
| PUT | /api/customer/agent/tickets/{id}/category | 变更分类 | changeCategory |
| POST | /api/customer/agent/tickets/{id}/claim | 抢单 | claim_1 |
| POST | /api/customer/agent/tickets/{id}/close | 关闭工单 | close_1 |
| GET | /api/customer/agent/tickets/{id}/execution |  | execution |
| POST | /api/customer/agent/tickets/{id}/hold | 挂起 | hold |
| GET | /api/customer/agent/tickets/{id}/messages | 工单消息回放 | messages_1 |
| PUT | /api/customer/agent/tickets/{id}/priority | 变更优先级 | changePriority |
| GET | /api/customer/agent/tickets/{id}/receipts/{clientMsgId} | 核对本人回复回执 | receipt_1 |
| POST | /api/customer/agent/tickets/{id}/reply | 坐席回复 | reply |
| POST | /api/customer/agent/tickets/{id}/resolve | 标记处理完毕 | resolve_1 |
| POST | /api/customer/agent/tickets/{id}/resume | 恢复处理 | resume |
| POST | /api/customer/agent/tickets/{id}/transfer | 转派 | transfer |
| POST | /api/customer/agui | AG-UI 协议对话(SSE) | agui |
| GET | /api/customer/analytics/business | 业务数据分析报表 | business |
| GET | /api/customer/approvals | 审批单列表 | list_3 |
| GET | /api/customer/approvals/{id} | 审批单详情 | get_2 |
| POST | /api/customer/approvals/{id}/approve | 放行审批单 | approve |
| POST | /api/customer/approvals/{id}/deny | 拒绝审批单 | deny |
| POST | /api/customer/assist | 坐席辅助建议 | assist |
| GET | /api/customer/assist/summary | 会话总结建议 | summary_1 |
| POST | /api/customer/attachment | 上传聊天附件 | upload |
| POST | /api/customer/auth/avatar | 上传头像 | uploadAvatar |
| POST | /api/customer/auth/login | 登录 | login |
| GET | /api/customer/auth/me | 当前登录信息 | me |
| POST | /api/customer/auth/register | 注册 | register |
| POST | /api/customer/auth/revoke-sessions | 撤销全部登录态 | revokeSessions |
| POST | /api/customer/chat | 同步对话 | chat |
| POST | /api/customer/chat/stream | 流式对话(SSE) | chatStream |
| POST | /api/customer/consult | 多 Agent 协作咨询 | consult |
| GET | /api/customer/csat/summary | 满意度汇总 | summary |
| GET | /api/customer/csat/{sessionId} | 查询调查状态 | status |
| POST | /api/customer/csat/{sessionId} | 提交满意度评分 | submit_1 |
| GET | /api/customer/diagnostics/session/{sessionId} | 会话诊断全景 | diagnose |
| GET | /api/customer/diagnostics/session/{sessionId}/audit | 审计事件下钻 | audit |
| POST | /api/customer/eval/intent | 跑意图评测标准集 | runIntent |
| POST | /api/customer/eval/quality | 跑回复质量评测标准集 | runQuality |
| GET | /api/customer/eval/runs | 最近运行记录 | recent |
| GET | /api/customer/eval/runs/{runId} | 单次运行详情 | detail_1 |
| GET | /api/customer/eval/runs/{runId}/comparison | 与上一版的对比 | comparison |
| GET | /api/customer/feedback | 查询某会话全部反馈 | listBySession |
| POST | /api/customer/feedback | 提交消息反馈 | submit |
| GET | /api/customer/feedback/{messageId} | 查询单条消息反馈 | get_1 |
| POST | /api/customer/forms/refund | 提交一轮退款信息 | collect |
| GET | /api/customer/handoffs | 工单列表 | list_2 |
| GET | /api/customer/handoffs/{id} | 工单详情 | get |
| POST | /api/customer/handoffs/{id}/claim | 坐席接单 | claim |
| POST | /api/customer/handoffs/{id}/resolve | 结案回收给 AI | resolve |
| GET | /api/customer/handoffs/{id}/routing-suggestions | 工单智能分配推荐 | routingSuggestions |
| GET | /api/customer/health | 健康检查 | health |
| POST | /api/customer/intent | 结构化意图识别 | classifyIntent |
| POST | /api/customer/notify/order-status | 订单状态主动通知 | notifyOrderStatus |
| POST | /api/customer/notify/survey | 满意度回访 | sendSurvey |
| POST | /api/customer/quality/inspect | 会话质检 | inspect |
| DELETE | /api/customer/session/{sessionId} | 结束会话 | endSession |
| POST | /api/customer/session/{sessionId}/interrupt | 安全中断会话 | interrupt |
| GET | /api/customer/user/orders | 我的订单列表 | list_1 |
| GET | /api/customer/user/orders/{orderId} | 订单详情 | detail |
| DELETE | /api/customer/user/privacy/memory | 删除本人长期记忆 | deleteMemory |
| GET | /api/customer/user/privacy/memory | 查看本人长期记忆 | memories |
| GET | /api/customer/user/privacy/memory-consent | 查询长期记忆同意状态 | consent |
| PUT | /api/customer/user/privacy/memory-consent | 授权或撤回长期记忆 | updateConsent |
| GET | /api/customer/user/privacy/memory/export | 导出本人长期记忆 | exportMemory |
| POST | /api/customer/user/privacy/memory/forget | 删除一条记忆 | forget |
| GET | /api/customer/user/quota | 我的额度 | myQuota |
| POST | /api/customer/user/sessions | 新建会话 | createSession |
| GET | /api/customer/user/sessions/{sessionId}/messages | 会话消息回放 | messages |
| GET | /api/customer/user/sessions/{sessionId}/messages/{messageId}/sources |  | sources |
| GET | /api/customer/user/sessions/{sessionId}/messages/{messageId}/sources/{sourceIndex} |  | preview |
| GET | /api/customer/user/sessions/{sessionId}/receipts/{clientMsgId} |  | receipt |
| GET | /api/customer/user/sessions/{sessionId}/refund-approvals | 本会话的退款审批办理记录 | list |
| GET | /api/customer/user/tickets | 我的工单分页 | listTickets |
| GET | /api/customer/user/tickets/{id} | 工单详情 | getTicket |
| POST | /api/customer/user/tickets/{id}/close | 关闭工单 | close |
| POST | /api/customer/user/tickets/{id}/confirm | 确认解决 | confirm |
| POST | /api/customer/user/tickets/{id}/handoff | 请求转人工 | handoff |
| POST | /api/customer/user/tickets/{id}/reject | 驳回 | reject |
| POST | /api/customer/user/tickets/{id}/reopen | 重新打开 | reopen |

## 运营管理服务：473 个 HTTP 接口

| 方法 | 路径 | 说明 | operationId |
|---|---|---|---|
| GET | /api/agent-call-stats/page |  | page_25 |
| GET | /api/agent-call-stats/summary |  | summary_3 |
| GET | /api/agent-call-stats/trend |  | trend |
| DELETE | /api/agent-call-stats/{id} |  | delete_23 |
| GET | /api/agent-call-stats/{id} |  | detail_8 |
| POST | /api/agent-call-stats/{id}/replay |  | replay |
| GET | /api/agent-call-stats/{id}/replay-manifest |  | replayManifest |
| GET | /api/aiconfig/agent |  | page_23 |
| POST | /api/aiconfig/agent |  | create_23 |
| GET | /api/aiconfig/agent-drafts |  | list_16 |
| GET | /api/aiconfig/agent-drafts/{draftId}/trials |  | list_17 |
| GET | /api/aiconfig/agent-drafts/{draftId}/trials/preview |  | preview_3 |
| GET | /api/aiconfig/agent-drafts/{draftId}/trials/{trialId} |  | get_18 |
| PUT | /api/aiconfig/agent-drafts/{draftId}/trials/{trialId} |  | start |
| DELETE | /api/aiconfig/agent-drafts/{id} |  | delete_22 |
| GET | /api/aiconfig/agent-drafts/{id} |  | get_17 |
| PUT | /api/aiconfig/agent-drafts/{id} |  | save_1 |
| GET | /api/aiconfig/agent-task/page |  | page_24 |
| GET | /api/aiconfig/agent-task/statuses |  | statuses |
| GET | /api/aiconfig/agent-task/{taskId} |  | get_16 |
| POST | /api/aiconfig/agent-task/{taskId}/cancel |  | cancel_2 |
| GET | /api/aiconfig/agent/{agentId}/publication-check |  | check |
| DELETE | /api/aiconfig/agent/{id} |  | delete_21 |
| GET | /api/aiconfig/agent/{id} |  | get_15 |
| PUT | /api/aiconfig/agent/{id} |  | update_21 |
| PUT | /api/aiconfig/agent/{id}/disable |  | disable_1 |
| PUT | /api/aiconfig/agent/{id}/enable |  | enable_1 |
| DELETE | /api/aiconfig/agent/{id}/memory |  | clearMemory |
| GET | /api/aiconfig/agent/{id}/memory |  | memory |
| GET | /api/aiconfig/channel-binding |  | list_15 |
| POST | /api/aiconfig/channel-binding |  | create_22 |
| POST | /api/aiconfig/channel-binding/{channelCode}/republish |  | republish |
| DELETE | /api/aiconfig/channel-binding/{id} |  | delete_20 |
| PUT | /api/aiconfig/channel-binding/{id} |  | update_20 |
| POST | /api/aiconfig/knowledge-base |  | create_20 |
| GET | /api/aiconfig/knowledge-base/options |  | options_2 |
| GET | /api/aiconfig/knowledge-base/page |  | page_22 |
| DELETE | /api/aiconfig/knowledge-base/{id} |  | delete_19 |
| GET | /api/aiconfig/knowledge-base/{id} |  | get_14 |
| PUT | /api/aiconfig/knowledge-base/{id} |  | update_19 |
| GET | /api/aiconfig/knowledge-base/{id}/projections |  | projections |
| PUT | /api/aiconfig/knowledge-base/{id}/status |  | updateStatus |
| POST | /api/aiconfig/knowledge-base/{id}/test-connectivity |  | testConnectivity_2 |
| GET | /api/aiconfig/knowledge-base/{id}/versions |  | versions_4 |
| POST | /api/aiconfig/knowledge-base/{id}/versions/{versionId}/project |  | project |
| GET | /api/aiconfig/knowledge-base/{id}/versions/{versionId}/publish-check |  | publishCheck |
| GET | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources |  | list_14 |
| POST | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources |  | create_21 |
| DELETE | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources/{sourceId} |  | delete_18 |
| PUT | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources/{sourceId} |  | update_18 |
| GET | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources/{sourceId}/documents/lineage |  | lineage |
| POST | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources/{sourceId}/sync |  | sync |
| GET | /api/aiconfig/knowledge-base/{knowledgeBaseId}/sources/{sourceId}/sync-runs |  | runs_1 |
| GET | /api/aiconfig/knowledge-base/{knowledgeBaseId}/versions/{versionId}/documents |  | documents |
| GET | /api/aiconfig/knowledge-base/{knowledgeBaseId}/versions/{versionId}/documents/{revisionId}/preview |  | preview_2 |
| GET | /api/aiconfig/mcp |  | page_21 |
| POST | /api/aiconfig/mcp |  | create_19 |
| DELETE | /api/aiconfig/mcp/{id} |  | delete_17 |
| GET | /api/aiconfig/mcp/{id} |  | get_13 |
| PUT | /api/aiconfig/mcp/{id} |  | update_17 |
| GET | /api/aiconfig/mcp/{id}/contract |  | latestContract |
| POST | /api/aiconfig/mcp/{id}/contract/capture |  | captureContract |
| GET | /api/aiconfig/mcp/{id}/contract/history |  | contractHistory |
| POST | /api/aiconfig/mcp/{id}/debug/call |  | debugCall |
| POST | /api/aiconfig/mcp/{id}/debug/tools |  | debugTools |
| POST | /api/aiconfig/mcp/{id}/test-connectivity |  | testConnectivity_1 |
| GET | /api/aiconfig/model |  | page_20 |
| POST | /api/aiconfig/model |  | create_16 |
| GET | /api/aiconfig/model-experiments |  | list_13 |
| POST | /api/aiconfig/model-experiments |  | create_18 |
| GET | /api/aiconfig/model-experiments/{id} |  | get_12 |
| GET | /api/aiconfig/model-experiments/{id}/arm-evaluations |  | armEvaluations |
| GET | /api/aiconfig/model-experiments/{id}/events |  | events |
| GET | /api/aiconfig/model-experiments/{id}/metrics |  | metrics |
| POST | /api/aiconfig/model-experiments/{id}/start |  | start_1 |
| POST | /api/aiconfig/model-experiments/{id}/stop |  | stop |
| GET | /api/aiconfig/model-routing-policies |  | list_12 |
| POST | /api/aiconfig/model-routing-policies |  | create_17 |
| GET | /api/aiconfig/model-routing-policies/{id} |  | get_11 |
| POST | /api/aiconfig/model-routing-policies/{id}/dry-run |  | dryRun |
| GET | /api/aiconfig/model-routing-policies/{id}/versions |  | versions_3 |
| POST | /api/aiconfig/model-routing-policies/{id}/versions |  | createVersion_1 |
| POST | /api/aiconfig/model-routing-policies/{id}/versions/validate |  | validate |
| PUT | /api/aiconfig/model-routing-policies/{id}/versions/{versionId}/activate |  | activate |
| GET | /api/aiconfig/model/asset-options |  | assetOptions |
| DELETE | /api/aiconfig/model/{id} |  | delete_16 |
| GET | /api/aiconfig/model/{id} |  | get_10 |
| PUT | /api/aiconfig/model/{id} |  | update_16 |
| GET | /api/aiconfig/model/{id}/certification |  | certification |
| GET | /api/aiconfig/model/{id}/certification-runs |  | certificationHistory |
| POST | /api/aiconfig/model/{id}/certifications |  | certify |
| PUT | /api/aiconfig/model/{id}/credential |  | rotateCredential |
| GET | /api/aiconfig/model/{id}/health |  | health |
| POST | /api/aiconfig/model/{id}/health-checks |  | healthCheck |
| GET | /api/aiconfig/model/{id}/health-events |  | healthEvents |
| PUT | /api/aiconfig/model/{id}/health-override |  | overrideHealth |
| GET | /api/aiconfig/model/{id}/impact |  | impact |
| POST | /api/aiconfig/model/{id}/test-connectivity |  | testConnectivity |
| GET | /api/aiconfig/runtime-publish/gate/policies |  | policies |
| PUT | /api/aiconfig/runtime-publish/gate/policies/{type} |  | savePolicy |
| GET | /api/aiconfig/runtime-publish/gate/tasks/{taskId} |  | task |
| POST | /api/aiconfig/runtime-publish/gate/tasks/{taskId}/override |  | override |
| POST | /api/aiconfig/runtime-publish/gate/tasks/{taskId}/retry |  | retry_1 |
| POST | /api/aiconfig/scheduled-task |  | create_15 |
| GET | /api/aiconfig/scheduled-task/page |  | page_19 |
| DELETE | /api/aiconfig/scheduled-task/{id} |  | delete_15 |
| GET | /api/aiconfig/scheduled-task/{id} |  | get_9 |
| PUT | /api/aiconfig/scheduled-task/{id} |  | update_15 |
| PUT | /api/aiconfig/scheduled-task/{id}/disable |  | disable |
| PUT | /api/aiconfig/scheduled-task/{id}/enable |  | enable |
| GET | /api/aiconfig/scheduled-task/{id}/runs |  | runs |
| POST | /api/aiconfig/scheduled-task/{id}/trigger |  | trigger |
| GET | /api/aiconfig/skill |  | page_18 |
| POST | /api/aiconfig/skill |  | create_14 |
| POST | /api/aiconfig/skill/parse-upload |  | parseUpload |
| DELETE | /api/aiconfig/skill/{id} |  | delete_14 |
| GET | /api/aiconfig/skill/{id} |  | get_8 |
| PUT | /api/aiconfig/skill/{id} |  | update_14 |
| GET | /api/aiconfig/skill/{id}/download |  | download_2 |
| GET | /api/aiconfig/skill/{id}/versions |  | versions_2 |
| GET | /api/auth/captcha |  | captcha |
| POST | /api/auth/change-password |  | changePassword |
| POST | /api/auth/email-code |  | sendEmailCode |
| POST | /api/auth/login |  | login |
| POST | /api/auth/login-captcha/challenge |  | loginCaptchaChallenge |
| POST | /api/auth/login-captcha/verify |  | verifyLoginCaptcha |
| POST | /api/auth/logout |  | logout |
| GET | /api/auth/me |  | me |
| POST | /api/auth/password-reset |  | resetPassword |
| POST | /api/auth/password-reset/email-code |  | sendPasswordResetEmailCode |
| GET | /api/auth/permissions |  | permissions |
| POST | /api/auth/register |  | register |
| GET | /api/auth/register-options |  | registerOptions |
| POST | /api/auth/sso-login |  | ssoLogin |
| GET | /api/badcase/page |  | page_17 |
| GET | /api/badcase/{id} |  | detail_7 |
| POST | /api/badcase/{id}/adopt-eval-case |  | adoptEvalCase |
| POST | /api/badcase/{id}/adopt-knowledge |  | adoptKnowledge |
| POST | /api/badcase/{id}/ignore |  | ignore |
| POST | /api/billing/aggregate |  | aggregate |
| GET | /api/billing/alerts |  | listAlerts |
| POST | /api/billing/alerts/{id}/ack |  | acknowledgeAlert |
| GET | /api/billing/bill |  | tenantBill |
| GET | /api/billing/export |  | export_1 |
| GET | /api/billing/forecast |  | forecast |
| GET | /api/billing/overview |  | platformOverview |
| GET | /api/billing/price |  | listPrice |
| POST | /api/billing/price |  | createPrice |
| DELETE | /api/billing/price/{id} |  | deletePrice |
| DELETE | /api/billing/quota |  | deleteQuota |
| GET | /api/billing/quota |  | listQuota |
| POST | /api/billing/quota |  | saveQuota |
| GET | /api/billing/reconciliation |  | reconciliation |
| GET | /api/business-outcomes/sessions |  | sessions_1 |
| GET | /api/business-outcomes/summary |  | summary_2 |
| POST | /api/channel-robots |  | create_13 |
| GET | /api/channel-robots/page |  | page_16 |
| DELETE | /api/channel-robots/{id} |  | delete_13 |
| PUT | /api/channel-robots/{id} |  | update_13 |
| GET | /api/config-version/list |  | listByTarget |
| GET | /api/config-version/page |  | page_15 |
| GET | /api/config-version/{id} |  | detail_6 |
| POST | /api/config-version/{id}/gray |  | grayRelease |
| POST | /api/config-version/{id}/rollback |  | rollback_1 |
| GET | /api/contentguard/hit-log/page |  | page_14 |
| GET | /api/contentguard/hit-log/stats |  | stats_1 |
| POST | /api/contentguard/rate-limit-rule |  | create_12 |
| GET | /api/contentguard/rate-limit-rule/algorithms |  | algorithms |
| GET | /api/contentguard/rate-limit-rule/dimensions |  | dimensions |
| GET | /api/contentguard/rate-limit-rule/page |  | page_13 |
| DELETE | /api/contentguard/rate-limit-rule/{id} |  | delete_12 |
| GET | /api/contentguard/rate-limit-rule/{id} |  | get_7 |
| PUT | /api/contentguard/rate-limit-rule/{id} |  | update_12 |
| PUT | /api/contentguard/rate-limit-rule/{id}/enabled |  | toggle_1 |
| POST | /api/contentguard/sensitive-word |  | create_11 |
| GET | /api/contentguard/sensitive-word/actions |  | actions |
| GET | /api/contentguard/sensitive-word/categories |  | categories |
| GET | /api/contentguard/sensitive-word/export |  | exportWords |
| POST | /api/contentguard/sensitive-word/import |  | importWords |
| GET | /api/contentguard/sensitive-word/page |  | page_12 |
| DELETE | /api/contentguard/sensitive-word/{id} |  | delete_11 |
| GET | /api/contentguard/sensitive-word/{id} |  | get_6 |
| PUT | /api/contentguard/sensitive-word/{id} |  | update_11 |
| PUT | /api/contentguard/sensitive-word/{id}/enabled |  | toggle |
| POST | /api/devtools/cert/keystore |  | keystore |
| POST | /api/devtools/cert/keystore/private-key |  | exportPrivateKey |
| POST | /api/devtools/cert/match |  | match |
| POST | /api/devtools/cert/parse |  | parse |
| POST | /api/devtools/cron/explain |  | explainCron |
| POST | /api/devtools/diff/text |  | diffText |
| POST | /api/devtools/format/convert |  | convertFormat |
| POST | /api/devtools/http/send |  | send |
| POST | /api/devtools/jwt/decode |  | decodeJwt |
| GET | /api/dict/items |  | listItems |
| POST | /api/dict/items |  | createItem |
| DELETE | /api/dict/items/{id} |  | deleteItem |
| PUT | /api/dict/items/{id} |  | updateItem |
| GET | /api/dict/options/{dictType} |  | options_1 |
| GET | /api/dict/types |  | listTypes |
| POST | /api/dict/types |  | createType |
| DELETE | /api/dict/types/{id} |  | deleteType |
| PUT | /api/dict/types/{id} |  | updateType |
| GET | /api/eval/datasets/versions/diff |  | diff |
| POST | /api/eval/datasets/versions/{releaseId}/review |  | review_3 |
| GET | /api/eval/datasets/{type}/cases |  | cases |
| POST | /api/eval/datasets/{type}/cases |  | createCase |
| DELETE | /api/eval/datasets/{type}/cases/{caseId} |  | deleteCase |
| PUT | /api/eval/datasets/{type}/cases/{caseId} |  | updateCase |
| GET | /api/eval/datasets/{type}/export |  | exportCases |
| POST | /api/eval/datasets/{type}/import |  | importCases |
| GET | /api/eval/datasets/{type}/versions |  | versions_1 |
| POST | /api/eval/datasets/{type}/versions |  | createVersion |
| POST | /api/eval/run |  | run |
| GET | /api/eval/runs |  | recent |
| GET | /api/eval/runs/{runId} |  | detail_5 |
| GET | /api/eval/runs/{runId}/comparison |  | comparison |
| GET | /api/governance/changes |  | list_11 |
| POST | /api/governance/changes/{id}/approve |  | approve_1 |
| GET | /api/governance/changes/{id}/audit |  | audit |
| POST | /api/governance/changes/{id}/reject |  | reject |
| GET | /api/improvement-cases/source/{sourceType}/{sourceKey} |  | bySource_1 |
| POST | /api/improvement-cases/source/{sourceType}/{sourceKey}/triage |  | triage |
| GET | /api/improvement-cases/{id} |  | detail_4 |
| POST | /api/improvement-cases/{id}/artifact |  | bindArtifact |
| POST | /api/improvement-cases/{id}/eval-case |  | createEvalCase |
| GET | /api/improvement-cases/{id}/knowledge-candidate |  | knowledgeCandidateReview |
| POST | /api/improvement-cases/{id}/knowledge-candidate |  | bindKnowledgeCandidate |
| POST | /api/improvement-cases/{id}/knowledge-candidate/publish |  | publishKnowledgeCandidate |
| POST | /api/improvement-cases/{id}/knowledge-candidate/reevaluate |  | reevaluateKnowledgeCandidate |
| POST | /api/improvement-cases/{id}/publish |  | publish_1 |
| POST | /api/improvement-cases/{id}/reevaluate |  | reevaluate |
| POST | /api/improvement-cases/{id}/refresh |  | refresh |
| POST | /api/knowledge/ask |  | ask |
| POST | /api/knowledge/index/build |  | buildIndex |
| GET | /api/knowledge/index/list |  | listIndexes |
| DELETE | /api/knowledge/index/{indexId} |  | deleteIndex |
| GET | /api/knowledge/index/{indexId} |  | getIndex |
| GET | /api/knowledge/search |  | search |
| GET | /api/login-images/** |  | image |
| GET | /api/login-images/list |  | list_10 |
| GET | /api/menu-icons/** |  | icon |
| GET | /api/menu/routes |  | routes |
| GET | /api/menu/version |  | version |
| GET | /api/message/page |  | page_11 |
| POST | /api/message/read-all |  | readAll |
| GET | /api/message/unread-count |  | unreadCount |
| POST | /api/message/{id}/read |  | read |
| POST | /api/open/agents/{agentCode}/chat |  | chat |
| POST | /api/open/agents/{agentCode}/chat/image |  | chatWithImage |
| GET | /api/open/channel/robots |  | robots |
| POST | /api/open/channel/sessions/reset |  | resetSession |
| POST | /api/open/channel/sessions/resolve |  | resolveSession |
| POST | /api/open/runtime-config/acks |  | acknowledge_1 |
| GET | /api/ops/csat/list |  | list_9 |
| GET | /api/ops/csat/summary |  | summary_1 |
| GET | /api/ops/dead-letter/list |  | list_8 |
| GET | /api/ops/dead-letter/stats |  | stats |
| POST | /api/ops/dead-letter/{id}/reopen |  | reopen |
| GET | /api/ops/knowledge-gap/candidates/source/{questionHash} |  | bySource |
| PUT | /api/ops/knowledge-gap/candidates/{id} |  | save |
| POST | /api/ops/knowledge-gap/fill |  | fill |
| GET | /api/ops/knowledge-gap/reviews/{questionHash} |  | detail_3 |
| POST | /api/ops/knowledge-gap/reviews/{questionHash} |  | review_2 |
| GET | /api/ops/knowledge-gap/top |  | top |
| GET | /api/ops/prompt-version/list |  | list_7 |
| GET | /api/ops/prompt-version/{fingerprint} |  | detail_2 |
| GET | /api/ops/semantic-cache/list |  | list_6 |
| DELETE | /api/ops/semantic-cache/scope/{scopeId} |  | clear |
| GET | /api/ops/semantic-cache/scopes |  | scopes |
| DELETE | /api/ops/semantic-cache/{id} |  | evict |
| POST | /api/sftp/action |  | change |
| GET | /api/sftp/allowlist |  | allowlist |
| PUT | /api/sftp/allowlist |  | saveAllowlist |
| POST | /api/sftp/bookmarks |  | bookmark |
| DELETE | /api/sftp/bookmarks/{id} |  | unbookmark |
| GET | /api/sftp/connections |  | list_5 |
| POST | /api/sftp/connections |  | create_10 |
| POST | /api/sftp/connections/fingerprint |  | fingerprint |
| POST | /api/sftp/connections/test |  | test_1 |
| DELETE | /api/sftp/connections/{id} |  | delete_10 |
| PUT | /api/sftp/connections/{id} |  | update_10 |
| PUT | /api/sftp/connections/{id}/grants |  | share |
| GET | /api/sftp/connections/{id}/logs |  | logs |
| GET | /api/sftp/download |  | download_1 |
| GET | /api/sftp/list |  | list_4 |
| GET | /api/sftp/locations |  | locations |
| GET | /api/sftp/media |  | media |
| GET | /api/sftp/preview |  | preview_1 |
| POST | /api/sftp/restore |  | restore |
| POST | /api/sftp/save |  | save_2 |
| GET | /api/sftp/subjects |  | subjects |
| POST | /api/sftp/transfer |  | transfer_1 |
| POST | /api/sftp/upload |  | upload_1 |
| POST | /api/sftp/upload/cancel |  | cancel_1 |
| GET | /api/sftp/upload/status |  | status |
| GET | /api/sftp/versions |  | versions |
| GET | /api/slo/alerts |  | alerts |
| GET | /api/slo/alerts/summary |  | alertSummary |
| POST | /api/slo/alerts/{id}/ack |  | acknowledge |
| GET | /api/slo/alerts/{id}/events |  | alertEvents |
| GET | /api/slo/policies |  | list_3 |
| POST | /api/slo/policies |  | upsert |
| POST | /api/slo/policies/{id}/evaluate |  | evaluate |
| GET | /api/sql/datasource |  | page_10 |
| POST | /api/sql/datasource |  | create_9 |
| GET | /api/sql/datasource/all |  | all |
| DELETE | /api/sql/datasource/{id} |  | delete_9 |
| GET | /api/sql/datasource/{id} |  | get_5 |
| PUT | /api/sql/datasource/{id} |  | update_9 |
| POST | /api/sql/datasource/{id}/test |  | test |
| GET | /api/sql/define |  | page_9 |
| POST | /api/sql/define |  | create_8 |
| DELETE | /api/sql/define/{id} |  | delete_8 |
| GET | /api/sql/define/{id} |  | get_4 |
| PUT | /api/sql/define/{id} |  | update_8 |
| POST | /api/sql/define/{id}/copy |  | copy |
| GET | /api/sql/define/{id}/params |  | listParams |
| POST | /api/sql/define/{id}/params |  | createParam |
| DELETE | /api/sql/define/{id}/params/{paramId} |  | deleteParam |
| PUT | /api/sql/define/{id}/params/{paramId} |  | updateParam |
| GET | /api/sql/define/{id}/transforms |  | listTransforms |
| POST | /api/sql/define/{id}/transforms |  | createTransform |
| DELETE | /api/sql/define/{id}/transforms/{transformId} |  | deleteTransform |
| PUT | /api/sql/define/{id}/transforms/{transformId} |  | updateTransform |
| POST | /api/sql/query/adhoc |  | adhoc |
| GET | /api/sql/query/adhoc/databases |  | databases |
| POST | /api/sql/query/adhoc/export |  | adhocExport |
| GET | /api/sql/query/adhoc/tables |  | tables |
| POST | /api/sql/query/execute |  | execute_1 |
| POST | /api/sql/query/export |  | export |
| GET | /api/sql/query/meta |  | meta |
| GET | /api/subject-quota/admin-users |  | pageAdminUsers |
| POST | /api/subject-quota/admin-users/level |  | assignAdminUserLevel |
| GET | /api/subject-quota/hits |  | listHits |
| GET | /api/subject-quota/hits/rank |  | rankHits |
| DELETE | /api/subject-quota/levels |  | deleteLevel |
| GET | /api/subject-quota/levels |  | listLevels |
| POST | /api/subject-quota/levels |  | saveLevel |
| GET | /api/subject-quota/users |  | pageUsers |
| POST | /api/subject-quota/users/level |  | assignUserLevel |
| GET | /api/system-tool |  | page_8 |
| GET | /api/system-tool/{id} |  | get_3 |
| PUT | /api/system-tool/{id} |  | update_7 |
| GET | /api/system/log |  | page_7 |
| GET | /api/system/login-image |  | list_2 |
| POST | /api/system/login-image |  | upload |
| PUT | /api/system/login-image/reorder |  | reorder_1 |
| DELETE | /api/system/login-image/{id} |  | delete_7 |
| PUT | /api/system/login-image/{id}/enabled |  | updateEnabled |
| POST | /api/system/menu |  | create_7 |
| GET | /api/system/menu/change-log |  | changeLog |
| POST | /api/system/menu/icon |  | uploadIcon |
| POST | /api/system/menu/publish |  | publish |
| PUT | /api/system/menu/reorder |  | reorder |
| GET | /api/system/menu/tree |  | tree_1 |
| DELETE | /api/system/menu/{id} |  | delete_6 |
| PUT | /api/system/menu/{id} |  | update_6 |
| POST | /api/system/permission |  | create_6 |
| GET | /api/system/permission/tree |  | tree |
| DELETE | /api/system/permission/{id} |  | delete_5 |
| PUT | /api/system/permission/{id} |  | update_5 |
| GET | /api/system/role |  | page_6 |
| POST | /api/system/role |  | create_5 |
| DELETE | /api/system/role/{id} |  | delete_4 |
| GET | /api/system/role/{id} |  | get_2 |
| PUT | /api/system/role/{id} |  | update_4 |
| GET | /api/system/user |  | page_5 |
| POST | /api/system/user |  | create_4 |
| GET | /api/system/user/approval-options |  | approvalOptions |
| DELETE | /api/system/user/{id} |  | delete_3 |
| GET | /api/system/user/{id} |  | get_1 |
| PUT | /api/system/user/{id} |  | update_3 |
| PUT | /api/system/user/{id}/approval |  | review |
| POST | /api/tenant |  | create_3 |
| PUT | /api/tenant |  | update_2 |
| GET | /api/tenant/current-view |  | currentView |
| GET | /api/tenant/options |  | options |
| GET | /api/tenant/page |  | page_4 |
| PUT | /api/tenant/switch-view |  | switchView |
| DELETE | /api/tenant/{id} |  | delete_2 |
| GET | /api/tenant/{id} |  | get |
| GET | /api/tenant/{id}/access-delivery |  | accessDelivery |
| GET | /api/tenant/{id}/offboarding |  | view |
| POST | /api/tenant/{id}/offboarding/archive |  | archive |
| GET | /api/tenant/{id}/offboarding/archive/download |  | download |
| POST | /api/tenant/{id}/offboarding/delivery |  | confirmDelivery |
| POST | /api/tenant/{id}/offboarding/erase |  | applyErase |
| POST | /api/tenant/{id}/offboarding/retry |  | retry |
| POST | /api/tenant/{id}/revoke-sessions |  | revokeSessions |
| PUT | /api/tenant/{id}/status |  | changeStatus |
| GET | /api/ticket/after-sales/approvals |  | approvals |
| POST | /api/ticket/after-sales/approvals/{id}/approve |  | approve |
| POST | /api/ticket/after-sales/approvals/{id}/confirm-execution |  | confirmExecution |
| POST | /api/ticket/after-sales/approvals/{id}/deny |  | deny |
| POST | /api/ticket/after-sales/approvals/{id}/sync |  | syncWriteBack |
| GET | /api/ticket/after-sales/invoices |  | invoices |
| POST | /api/ticket/after-sales/invoices/{id}/issue |  | issueInvoice |
| POST | /api/ticket/after-sales/invoices/{id}/reject |  | rejectInvoice |
| GET | /api/ticket/after-sales/requests |  | requests |
| POST | /api/ticket/after-sales/requests/{refundNo}/approve |  | approveRequest |
| POST | /api/ticket/after-sales/requests/{refundNo}/complete |  | completeRequest |
| POST | /api/ticket/after-sales/requests/{refundNo}/deny |  | denyRequest |
| GET | /api/ticket/after-sales/summary |  | summary |
| GET | /api/ticket/orders/page |  | page_3 |
| GET | /api/ticket/orders/{orderId} |  | detail_1 |
| POST | /api/ticket/orders/{orderId}/cancel |  | cancel |
| POST | /api/ticket/orders/{orderId}/modify-address |  | modifyAddress |
| GET | /api/ticket/page |  | page_2 |
| GET | /api/ticket/ws-credential |  | wsCredential |
| GET | /api/ticket/{id} |  | detail |
| GET | /api/ticket/{id}/assist |  | assist |
| PUT | /api/ticket/{id}/category |  | category |
| POST | /api/ticket/{id}/claim |  | claim |
| POST | /api/ticket/{id}/close |  | close |
| GET | /api/ticket/{id}/execution |  | execution |
| POST | /api/ticket/{id}/hold |  | hold |
| GET | /api/ticket/{id}/messages |  | messages_1 |
| PUT | /api/ticket/{id}/priority |  | priority |
| GET | /api/ticket/{id}/receipts/{clientMsgId} |  | receipt_2 |
| POST | /api/ticket/{id}/reply |  | reply |
| POST | /api/ticket/{id}/resolve |  | resolve |
| POST | /api/ticket/{id}/resume |  | resume |
| POST | /api/ticket/{id}/transfer |  | transfer |
| GET | /api/workbench/agent/site |  | site |
| POST | /api/workbench/script/generate |  | generate |
| GET | /api/workbench/site |  | page_1 |
| POST | /api/workbench/site |  | create_2 |
| DELETE | /api/workbench/site/{id} |  | delete_1 |
| PUT | /api/workbench/site/{id} |  | update_1 |
| GET | /api/workbench/site/{id}/secret |  | secret |
| GET | /api/workbench/token |  | list_1 |
| POST | /api/workbench/token |  | create_1 |
| DELETE | /api/workbench/token/{id} |  | revoke |
| GET | /api/workspace/ai-coding-audit |  | page |
| GET | /api/workspace/project |  | list |
| POST | /api/workspace/project |  | create |
| DELETE | /api/workspace/project/{id} |  | delete |
| PUT | /api/workspace/project/{id} |  | update |
| GET | /api/workspace/project/{id}/sessions |  | listSessions |
| POST | /api/workspace/project/{id}/sessions |  | addSession |
| DELETE | /api/workspace/project/{id}/sessions/{agentCode}/{sessionId} |  | removeSession |
| POST | /api/workspace/{agentCode}/chat/attachment |  | parseAttachment |
| GET | /api/workspace/{agentCode}/chat/attachment/{attachmentId} |  | attachmentDetail |
| GET | /api/workspace/{agentCode}/chat/attachment/{attachmentId}/file |  | attachmentFile |
| POST | /api/workspace/{agentCode}/chat/plan/confirm |  | confirmPlan_1 |
| GET | /api/workspace/{agentCode}/chat/sessions |  | sessions |
| POST | /api/workspace/{agentCode}/chat/sessions/{sessionId}/interrupt |  | interrupt_1 |
| GET | /api/workspace/{agentCode}/chat/sessions/{sessionId}/messages |  | messages |
| GET | /api/workspace/{agentCode}/chat/sessions/{sessionId}/messages/{messageId}/sources |  | sources |
| GET | /api/workspace/{agentCode}/chat/sessions/{sessionId}/messages/{messageId}/sources/{sourceId}/preview |  | preview |
| GET | /api/workspace/{agentCode}/chat/sessions/{sessionId}/receipts/{clientMessageId} |  | receipt_1 |
| POST | /api/workspace/{agentCode}/chat/stream |  | stream_1 |
| GET | /api/workspace/{agentCode}/vibecoding/artifacts |  | artifacts |
| POST | /api/workspace/{agentCode}/vibecoding/commit-message |  | commitMessage |
| POST | /api/workspace/{agentCode}/vibecoding/diagnose |  | diagnose |
| POST | /api/workspace/{agentCode}/vibecoding/execute |  | execute |
| GET | /api/workspace/{agentCode}/vibecoding/file-content |  | fileContent |
| PUT | /api/workspace/{agentCode}/vibecoding/file-content |  | saveFileContent |
| GET | /api/workspace/{agentCode}/vibecoding/files |  | files |
| GET | /api/workspace/{agentCode}/vibecoding/git-diff |  | gitDiff |
| POST | /api/workspace/{agentCode}/vibecoding/plan/confirm |  | confirmPlan |
| POST | /api/workspace/{agentCode}/vibecoding/pr-description |  | prDescription |
| POST | /api/workspace/{agentCode}/vibecoding/refactor |  | refactor |
| POST | /api/workspace/{agentCode}/vibecoding/review |  | review_1 |
| GET | /api/workspace/{agentCode}/vibecoding/review-task/{taskId} |  | reviewTask |
| POST | /api/workspace/{agentCode}/vibecoding/rollback |  | rollback |
| GET | /api/workspace/{agentCode}/vibecoding/sandbox-mode |  | sandboxMode |
| GET | /api/workspace/{agentCode}/vibecoding/sandbox/config |  | sandboxConfig |
| GET | /api/workspace/{agentCode}/vibecoding/sandbox/sessions |  | sandboxes |
| DELETE | /api/workspace/{agentCode}/vibecoding/sandbox/sessions/{sessionId} |  | cleanupSandbox |
| POST | /api/workspace/{agentCode}/vibecoding/sessions/{sessionId}/interrupt |  | interrupt |
| GET | /api/workspace/{agentCode}/vibecoding/sessions/{sessionId}/receipts/{clientMessageId} |  | receipt |
| POST | /api/workspace/{agentCode}/vibecoding/stream |  | stream |
