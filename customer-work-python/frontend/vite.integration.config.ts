import { defineConfig } from 'vite'
import config from './vite.config.ts'

const target = process.env.TEST_CUSTOMER_BACKEND ?? ''
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(target)) throw new Error('An isolated local test backend is required')
export default defineConfig({
  ...config,
  server: { ...config.server, proxy: {
    '/api': { target, changeOrigin: true },
    '/ws': { target: target.replace('http:', 'ws:'), ws: true },
  } },
})
