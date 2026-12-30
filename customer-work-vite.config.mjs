import vue from 'file:///D:/AI_project/customer_work_clone/customer-work-app/node_modules/@vitejs/plugin-vue/dist/index.mjs'
import { fileURLToPath } from 'node:url'

export default {
  plugins: [vue()],
  resolve: { alias: { '@': fileURLToPath(new URL('file:///D:/AI_project/customer_work_clone/customer-work-app/src/')) } },
  server: {
    host: '127.0.0.1',
    port: 5175,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:18080', changeOrigin: true },
      '/ws': { target: 'ws://127.0.0.1:18080', ws: true },
    },
  },
}
