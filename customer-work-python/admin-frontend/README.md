# 运营后台前端（Python 移植基础）

本目录从本机 Customer Work Java 基线 `ee247296ec2fca3195d6ab641b771e0137493dc3` 的 `customer-admin-web` 复制，保留原 Vue 3、Element Plus 页面及测试，许可见 [LICENSE](LICENSE)。

这只是原界面的移植基础。Python 后台提供本地账号和滑块登录，并已接入用户工单页面的部分 HTTP 和 WebSocket 能力（见上级 `ADMIN_IDENTITY.md`）；完整动态菜单和大部分业务接口仍未对接，不能作为完整运营后台使用。页面和接口将按根目录 `phase0/功能逐项对照与验收.md` 逐项对接、验证。

开发时在本目录执行 `npm ci`、`npm run dev`；开发端口为 5178，`/api` 代理至本机 Python 后端 `127.0.0.1:18100`，不会自动使用原 Java 后台。运行 `npm run test:unit` 和 `npm run build` 验证前端。
