// 主页文案与示例数据。
// 红线：答主必须来自真实检索，不得由 AI 虚构。因此本文件不包含任何知乎答主姓名或链接，
// 知乎卡片一律来自实时接口 /api/explore/inspirations。

import sampleCat from '../assets/sample-cat.png'
import sampleTicket from '../assets/sample-ticket.png'
import sampleCoffee from '../assets/sample-coffee.png'
import sampleAstronaut from '../assets/sample-astronaut.png'

// 适龄过滤（本地启发式）。热榜实测儿童适用率低（30 条中约 4 条可用），
// 因此先剔除明显不适合儿童的条目，再按儿童友好词排序。
// 说明：后端对提问、原文与讲稿另有内容安全过滤，这里只负责热榜选题这一层。
const BLOCK_TERMS = [
  '如何看待', '如何评价', '怎么看待', '怎么评价', '怎样看待', '怎样评价',
  '竞标', '订单', '供应链', '零部件', '营收', '利润', '并购', '融资', '上市', 'IPO', '车企', '销量', '关税',
  '比亚迪', '丰田', '本田', '特斯拉', '英伟达', '马斯克', '特朗普', '拜登',
  '战争', '军事', '武器', '枪', '导弹', '核', '爆炸', '恐怖', '尸体', '死亡', '身亡', '遇难', '伤亡', '失联', '救援', '灾情', '级地震', '进展', '去世', '自杀', '抑郁',
  '杀', '血腥', '暴力', '犯罪', '监狱', '法院', '诈骗', '毒品', '赌博', '彩票', '起诉', '维权', '通报',
  '性', '怀孕', '堕胎', '恋爱', '相亲', '结婚', '离婚', '彩礼', '婆媳', '绯闻', '塌房', '饭圈',
  '股票', '基金', '股价', '市值', '财报', '房价', '房贷', '贷款', '理财', '保险', '工资', '裁员', '失业', '就业', '职场', '加班', '考研', '考公', '编制',
  '政治', '总统', '主席', '领导人', '选举', '游行', '外交', '制裁',
  '癌', '肿瘤', '病毒', '疫苗', '疫情', '车祸', '灾难', '事故', '坠亡',
  '算命', '星座', '塔罗', '灵异', '鬼', '迷信'
]

const ALLOW_TERMS = [
  '动物', '昆虫', '鸟', '鱼', '猫', '狗', '恐龙', '植物', '花', '树', '森林', '海洋', '鲸', '海豚', '猪笼草',
  '太空', '宇宙', '星球', '火星', '月亮', '太阳', '星星', '火箭', '宇航', '天文', '日晷',
  '天气', '云', '雨', '雪', '彩虹', '闪电', '风', '火山', '自然',
  '物理', '化学', '数学', '几何', '光', '声音', '磁', '电', '水', '冰', '火', '原理', '发明',
  '建筑', '桥', '房子', '屋顶', '屋檐', '神兽', '博物馆', '文物', '历史', '古代', '朝代', '先秦', '青铜', '编钟', '地理', '山', '河',
  '食物', '水果', '蔬菜', '面包', '牛奶', '糖', '盐', '美食',
  '音乐', '乐器', '美术', '画', '书', '故事', '玩具', '体育', '足球', '篮球', '跑步',
  '机械', '火车', '飞机', '轮船', '自行车', '钟表', '相机', '打字机', '留声机', '六分仪', '键盘'
]

export function isChildSafe(text) {
  const s = String(text || '')
  if (!s) return false
  return !BLOCK_TERMS.some(term => s.includes(term))
}

export function childScore(text) {
  const s = String(text || '')
  return ALLOW_TERMS.reduce((n, term) => n + (s.includes(term) ? 1 : 0), 0)
}

// 从实时热榜里挑出真正适合儿童的好奇话题：必须通过黑名单且至少命中 1 个正向科普/博物主题词
export function pickChildTopics(items, limit = 2) {
  const list = Array.isArray(items) ? items : []
  return list
    .filter(item => item && isChildSafe(item.title))
    .map(item => ({ ...item, score: childScore(item.title) }))
    .filter(item => item.score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, limit)
}

// 示范图：内置素材，兼作加载失败兜底。探索照常记入图鉴并标注「练习」。
export const DEMO_SAMPLES = [
  { id: 'cat', label: '小猫', file: sampleCat },
  { id: 'ticket', label: '车票', file: sampleTicket },
  { id: 'coffee', label: '咖啡杯', file: sampleCoffee },
  { id: 'astronaut', label: '宇航员', file: sampleAstronaut }
]

// 大标题问候：比气泡更短，先让「有伙伴在等我」这件事成立
export function greetingFor(mode) {
  if (mode === 'cold') return 'Hi，我是刘看山'
  if (mode === 'review') return 'Hi，有枚印章想你了'
  return 'Hi，又见面啦'
}

// 开场白：先文字气泡，孩子点击后才朗读（浏览器自动播放限制）
// hasRelated 表示第一张知乎卡确实与上次发现相关；不相关时不能承诺「有朋友写过这件事」。
export function openingFor(mode, ctx = {}) {
  if (mode === 'cold') {
    return '你好呀，我是刘看山！我看到好多好玩的东西，想和你一起弄明白。今天先从哪个开始？'
  }
  if (mode === 'review') {
    const label = ctx.dueLabel || '这枚印章'
    return `${label}那枚印章有点淡了。你还记得，它是怎么回事吗？`
  }
  const q = ctx.openQuestion
  const items = ctx.items || []
  if (q && ctx.hasRelated) {
    return `你上次问我，${q}。知乎上有朋友写过这件事，我们一起看看？`
  }
  if (q) {
    return `你上次问我，${q}。我还没找到写过这件事的朋友，先看看今天知乎上有什么热闹的问题？`
  }
  if (items.length) {
    return `上次我们一起看了${items.slice(0, 2).join('、')}，真有意思。今天想接着看看什么？`
  }
  return '我记着上次的发现呢。今天想接着看看什么？'
}

// 任务卡：把上次的发现变成一次实拍
export function taskFor(ctx = {}) {
  const item = (ctx.items || [])[0]
  if (item) {
    return {
      title: `找找身边的${item}`,
      meta: '预计 3 分钟 · 拍一张就能开始'
    }
  }
  return {
    title: '拍下一件你今天觉得好奇的东西',
    meta: '预计 3 分钟 · 拍一张就能开始'
  }
}

// 讲解接口不可用时的降级文案。
// 只用真实热榜问题与真实链接，不生成任何答主署名或原文摘录。
export function fallbackExplain(topic) {
  return {
    fallback: true,
    text: `这个问题是知乎上真实存在的问题：「${topic.title}」。` +
      '我先记下它啦。等讲解接口接上，我会把写过这件事的朋友和原文找出来讲给你听。' +
      '现在你可以先看看身边的实物，拍一张给我看看。',
    guide: '想现在就动手试试吗？',
    sources: [{
      author: '',
      title: topic.title,
      url: topic.url || '',
      excerpt: ''
    }]
  }
}
