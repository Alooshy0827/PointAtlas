import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// 静态包携带自身的构建信息。部署机器无需 Git，源码压缩包构建时允许缺少提交号。
function buildVersion() {
  const cwd = fileURLToPath(new URL('.', import.meta.url))
  const git = (...args) => execFileSync('git', args, {
    cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore']
  }).trim()
  const version = { commit: 'unknown', dirty: null, build_time: new Date().toISOString() }
  try {
    version.commit = git('rev-parse', '--short', 'HEAD')
    version.dirty = !!git('status', '--porcelain', '--untracked-files=no')
  } catch { /* 仅有源码 */ }
  return version
}
const version = buildVersion()

// 主页与探索页由同一个 FastAPI 服务托管：开发期把 /api、/assets 与探索页 HTML 代理到本机探索服务，
// 构建产物 dist/ 为纯静态文件，可直接挂到后端（见 README 的挂载说明）。
const EXPLORE_TARGET = 'http://127.0.0.1:18765'

const proxy = {
  '/api': { target: EXPLORE_TARGET, changeOrigin: true },
  // 独立探索脚本使用正式站点的图片路径，避免开发服务器将它回退成 index.html。
  '/home/assets/inspirations/': { target: EXPLORE_TARGET, changeOrigin: true },
  // 探索页的样式、脚本与图片资源
  '/assets': { target: EXPLORE_TARGET, changeOrigin: true },
  // 探索页 HTML（后端把它挂在 /），主页从这里取 #call
  '/explore-page': { target: EXPLORE_TARGET, changeOrigin: true, rewrite: () => '/' }
}

export default defineConfig({
  define: { __HOME_BUILD__: JSON.stringify(version) },
  plugins: [vue(), {
    name: 'pointatlas-version',
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify(version) + '\n' })
    }
  }],
  // 相对基址：dist 被挂到任意子路径（如 /home/）都能正确解析资源
  base: './',
  server: {
    port: 5173,
    strictPort: false,
    proxy
  },
  preview: {
    port: 4173,
    proxy
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    assetsDir: 'assets',
    // 字体与示范图放在 public/assets，不参与哈希打包
    chunkSizeWarningLimit: 900
  }
})
