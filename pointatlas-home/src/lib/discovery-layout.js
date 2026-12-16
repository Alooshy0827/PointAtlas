// 以分支中心为锚点排版。展示每个主题最新的两篇，点主题可读全部。
export function discoveryLayout(themes, compact) {
  const n = themes.length
  const cols = compact ? 1 : 2
  const rows = Math.ceil(n / cols)
  const dense = !compact && n > 6
  const height = compact ? 156 + rows * 156 : Math.max(552, rows * (dense ? 146 : 213))
  const width = compact ? 414 : 1160
  const center = compact ? {x: 207, y: 74} : {x: n === 1 ? 234 : 553, y: height / 2 - 9}
  const leftN = Math.floor(n / 2)
  const branches = themes.map((theme, i) => {
    const left = i < leftN
    const siblings = left ? leftN : n - leftN
    const slot = left ? i : i - leftN
    const x = compact ? 113 : left ? 319 : n === 1 ? 562 : 801
    const y = compact ? 228 + i * 156 : (slot + .5) * height / siblings
    const shown = [...theme.entries].sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, dense ? 1 : 2)
    const span = compact ? 35 : siblings === 1 ? 118 : siblings === 2 ? 68 : 51
    const leaves = shown.map((entry, index) => ({
      entry,
      x: compact ? 307 : left ? 117 : n === 1 ? 907 : 1039,
      y: y + (shown.length === 1 ? 0 : index ? span : -span)
    }))
    return { theme, x, y, leaves }
  })
  return { width, height, center, branches, compact, dense }
}

// 曲线在卡片中点水平进出，窄屏改用左侧连续的主干，以便上下浏览。
export function discoveryCurve(from, to) {
  const mid = (from.x + to.x) / 2
  return `M${from.x} ${from.y}C${mid} ${from.y} ${mid} ${to.y} ${to.x} ${to.y}`
}
