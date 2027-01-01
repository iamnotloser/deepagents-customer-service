# 测试环境隔离

单元测试只能使用本次进程创建的临时 SQLite 库。不能依赖某个测试文件先设置 `DATABASE_URL`：如果其他文件先导入 `app.config`，配置会被缓存，之后只改环境变量无法改变已经创建的引擎。

`tests/conftest.py` 在用例模块导入前调用 `isolation_support.configure_test_environment()`，统一生成数据库、上传目录和测试凭据，不读取开发模型密钥作为测试凭据。若应用配置已经以其他目标加载，测试直接失败；请启动新的测试进程，不在已加载开发配置的进程内调用 `pytest.main()`。

负责 `Base.metadata.drop_all()` 的共享客户夹具在清理前检查 SQLite 后端、规范化文件路径和本进程注册的唯一测试根目录。SQLAlchemy 的 pytest 连接执行钩子进一步拒绝非 SQLite SQL。URL 校验使用实际文件路径，避免 Windows 盘符的 URL 百分号编码差异影响判断。不要关闭这些保护来让测试通过。

验证入口：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_database_isolation.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_system_http.py tests/test_system_tool_runtime.py -q
.\.venv\Scripts\python.exe -m pytest tests -q
```

顺序回归特意先导入 HTTP 模块再加载客户夹具，验证仍使用同一临时数据库；另验证预加载错误配置和错误清理目标在 DDL 之前失败。配置缓存问题一旦被发现，须检查实际数据库，而不能仅依赖 Alembic 版本号或连接健康检查判断数据是否完整。

真实 MySQL 验证通过独立 `scripts.check_mysql_*` 入口执行，脚本仅在固定本机 Docker 实例上创建带随机 UUID 的 `cw_test_` 库，校验名称后清理该库，不使用开发库作为测试目标。迁移测试也显式传入临时 SQLite 数据库路径。测试日志、数据库导出、恢复日志及用户密钥不能加入 Git。
