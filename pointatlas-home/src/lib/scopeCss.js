// 把探索页的全局样式收进一个容器，避免和主页的类名互相污染。
// 探索页有 .dock / .sheet / .empty / .chip / .pill 等类名，主页也有同名但含义不同的类。
//
// 规则：
// - 选择器前面加容器类；
// - html / body / :root 换成容器本身（探索页靠它们设令牌与底色）；
// - @keyframes 原样保留（关键帧名字是全局的，不能加前缀）；
// - @media / @supports / @container 递归处理内部；
// - options.dropFontFace 为真时丢掉 @font-face：主页已经用 tokens.css 声明了同名 KuaiLe 字体，
//   再注入一份会让同一个字体被浏览器下载两遍（各约 1.5 MB）。

const ATOMIC_AT = /^@(keyframes|-webkit-keyframes|font-face)/i
const NESTED_AT = /^@(media|supports|container)/i
const ROOT_SELECTOR = /^(html|body|:root)$/i

function scopeSelectorList(prelude, scope) {
  const cleaned = prelude.replace(/\/\*[\s\S]*?\*\//g, '')
  return cleaned
    .split(',')
    .map(part => {
      const sel = part.trim()
      if (!sel) return sel
      if (ROOT_SELECTOR.test(sel)) return scope
      return `${scope} ${sel}`
    })
    .join(', ')
}

export function scopeCss(css, scope, options = {}) {
  const dropFontFace = options.dropFontFace === true
  let out = ''
  let i = 0
  while (i < css.length) {
    if (css.startsWith('/*', i)) {
      const end = css.indexOf('*/', i + 2)
      if (end === -1) break
      out += css.slice(i, end + 2)
      i = end + 2
      continue
    }
    const open = css.indexOf('{', i)
    if (open === -1) {
      out += css.slice(i)
      break
    }
    let depth = 1
    let j = open + 1
    while (j < css.length && depth > 0) {
      if (css[j] === '{') depth++
      else if (css[j] === '}') depth--
      j++
    }
    const prelude = css.slice(i, open)
    const body = css.slice(open + 1, j - 1)
    const head = prelude.replace(/\/\*[\s\S]*?\*\//g, '').trim()
    if (dropFontFace && /^@font-face/i.test(head)) {
      // 丢掉整段 @font-face，不写进输出
    } else if (ATOMIC_AT.test(head)) {
      out += `${prelude}{${body}}`
    } else if (NESTED_AT.test(head)) {
      out += `${prelude}{${scopeCss(body, scope)}}`
    } else {
      out += `${scopeSelectorList(prelude, scope)}{${body}}`
    }
    i = j
  }
  return out
}
