<script setup lang="ts">
import { useAuthStore } from '@/store/auth'
const auth = useAuthStore()
</script>

<template>
  <div class="app-frame" :class="{ 'app-frame--signed-in': auth.isLoggedIn }">
    <aside v-if="auth.isLoggedIn" class="desktop-sidebar" aria-label="主导航">
      <div class="brand"><span class="brand-mark">C</span><div><strong>客服中心</strong><small>Customer service</small></div></div>
      <p class="nav-title">服务空间</p>
      <nav>
        <router-link to="/messages"><span>▤</span>会话记录</router-link>
        <router-link to="/chat"><span>◌</span>咨询客服</router-link>
        <router-link to="/orders"><span>▦</span>我的订单</router-link>
        <router-link to="/profile"><span>○</span>个人中心</router-link>
      </nav>
      <div class="sidebar-footer">需要帮助？<br /><strong>我们随时为您服务</strong></div>
    </aside>
    <main class="mobile-shell"><router-view /></main>
  </div>
</template>

<style scoped>
.app-frame { min-height: 100dvh; }
.desktop-sidebar { display: none; }
.mobile-shell {
  position: relative;
  width: 100%;
  max-width: var(--cw-shell-width);
  min-height: 100vh;
  min-height: 100dvh;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  isolation: isolate;
  overflow-x: hidden;
  background: var(--cw-page-bg);
  box-shadow: 0 28px 76px rgba(31, 48, 78, 0.2);
}

@media (max-width: 480px) {
  .mobile-shell {
    box-shadow: none;
  }
}
@media (min-width: 900px) {
  .app-frame--signed-in { display: flex; width: min(1440px, 100%); margin: 0 auto; background: #fff; }
  .app-frame--signed-in .mobile-shell { flex: 1; min-width: 0; width: auto; max-width: none; margin: 0; box-shadow: none; }
  .desktop-sidebar { display: flex; flex-direction: column; flex: 0 0 228px; min-height: 100dvh; padding: 30px 18px; background: #172c57; color: #fff; box-sizing: border-box; }
  .brand { display: flex; align-items: center; gap: 12px; padding: 0 8px 30px; }
  .brand-mark { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 12px; background: #557ded; font-size: 22px; font-weight: 800; }
  .brand strong, .brand small { display: block; }
  .brand small { color: #b6c4e4; font-size: 11px; margin-top: 3px; }
  .nav-title { margin: 16px 10px 10px; font-size: 12px; color: #a6b8dc; }
  nav { display: grid; gap: 6px; }
  nav a { color: #dce6fb; text-decoration: none; padding: 12px; border-radius: 10px; font-size: 14px; }
  nav a span { display: inline-block; width: 26px; font-size: 18px; }
  nav a:hover, nav a.router-link-active { background: #2c497e; color: #fff; }
  nav a:focus-visible { outline: 3px solid #a8c4ff; }
  .sidebar-footer { margin-top: auto; padding: 16px 12px; border-top: 1px solid #41577e; font-size: 12px; line-height: 1.9; color: #b6c4e4; }
  .sidebar-footer strong { color: #fff; font-size: 13px; }
}
</style>
