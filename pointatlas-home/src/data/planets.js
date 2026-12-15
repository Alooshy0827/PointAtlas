// 星球：本地兜底定义与分组计算。
// 正式定义以服务端为准（GET /api/explore/planets），这里只在后端不可达时顶上。
// 分类同理：优先用服务端的 POST /api/explore/topic/classify，失败才用下面的关键词规则。

export const LOCAL_PLANETS = [
  { id: 'animal', name: '动物星球', hint: '会跑会飞会爬的', color: '#e8a35c', goal: 6 },
  { id: 'plant', name: '植物星球', hint: '长在地上和枝头的', color: '#7fb069', goal: 6 },
  { id: 'space', name: '太空星球', hint: '抬头就能看见的远方', color: '#6c80c4', goal: 6 },
  { id: 'build', name: '建筑星球', hint: '人盖出来的东西', color: '#c98b6b', goal: 6 },
  { id: 'nature', name: '自然星球', hint: '山水云雨和石头', color: '#5fa8a0', goal: 6 },
  { id: 'life', name: '生活星球', hint: '每天都会用到的小东西', color: '#d9a441', goal: 6 },
  // 花时记美术包：21 花信 + 六大功效分组（目标数与内容库实际条数一致）
  { id: 'huaxin', name: '花信星球', hint: '二十四番花信风', color: '#d98aa5', goal: 21 },
  { id: 'qingre', name: '清热星球', hint: '清热类的花', color: '#4f9d8b', goal: 8 },
  { id: 'liqi', name: '理气星球', hint: '理气类的花', color: '#8fa0d9', goal: 8 },
  { id: 'huoxue', name: '活血星球', hint: '活血类的花', color: '#c9667a', goal: 7 },
  { id: 'zhixue', name: '止血星球', hint: '止血类的花', color: '#9a8f6b', goal: 8 },
  { id: 'zhike', name: '止咳星球', hint: '止咳平喘类的花', color: '#6fa3c7', goal: 6 },
  { id: 'anshen', name: '安神星球', hint: '养心安神类的花', color: '#9b86c9', goal: 8 }
]

export const UNKNOWN_PLANET = {
  id: 'unknown',
  name: '迷雾星球',
  hint: '还没认出来属于哪里',
  color: '#9aa7b8',
  goal: 0
}

const TERMS = {
  animal: [
    '蝉', '虫', '鸟', '鱼', '猫', '狗', '兽', '蝶', '蜂', '蛙', '蛇', '龟', '兔', '马', '牛', '羊',
    '猪', '鸡', '鸭', '鹅', '象', '猴', '虎', '狮', '狼', '熊', '鹿', '鲸', '豚', '虾', '蟹', '贝',
    '螺', '蚂蚁', '蜘蛛', '蜻蜓', '螳螂', '萤火虫', '恐龙', '化石', '骨骼', '羽毛', '卵', '蛋', '巢',
    '蜕', '蛹', '幼虫', '成虫'
  ],
  plant: [
    '花', '草', '树', '叶', '根', '茎', '果', '种子', '莲', '蓬', '竹', '松', '梅', '兰', '菊',
    '桃', '李', '杏', '梨', '苹果', '香蕉', '西瓜', '葡萄', '草莓', '蘑菇', '菌', '苔', '蕨',
    '稻', '麦', '豆', '瓜', '藤', '芽', '苗', '枝', '树干', '年轮', '花瓣', '花粉'
  ],
  space: [
    '星', '月', '太阳', '火星', '宇宙', '火箭', '卫星', '宇航', '航天', '陨石', '彗星', '银河',
    '行星', '黑洞', '望远镜', '空间站', '登月', '流星', '星座', '星云', '地球'
  ],
  build: [
    '屋', '房', '楼', '塔', '桥', '墙', '门', '窗', '柱', '瓦', '砖', '脊', '寺', '庙', '宫',
    '殿', '城', '碑', '钟', '亭', '阁', '廊', '台阶', '屋檐', '斗拱', '拱', '檐', '梁', '榫',
    '卯', '石狮', '门墩', '照壁'
  ],
  nature: [
    '石', '岩', '山', '水', '河', '湖', '海', '泉', '瀑', '云', '雨', '雪', '雷', '电', '风',
    '雾', '霜', '虹', '火', '冰', '沙', '土', '泥', '矿', '晶', '钟乳', '火山', '地震', '潮',
    '浪', '沙滩', '泥土', '岩石', '水滴'
  ],
  life: [
    '车', '船', '机', '钟', '表', '灯', '杯', '碗', '盘', '筷', '勺', '锅', '刀', '书', '笔',
    '纸', '墨', '棋', '琴', '鼓', '笛', '相机', '电脑', '电话', '电视', '冰箱', '洗衣机', '鞋',
    '帽', '衣', '伞', '锁', '钥', '镜', '梳', '皂', '刷', '票', '卡', '钱', '币', '邮票', '章',
    '晷', '秤', '算盘', '钥匙', '纽扣', '拉链', '电池', '磁铁'
  ]
}

export function localDefinitions() {
  return [...LOCAL_PLANETS, UNKNOWN_PLANET]
}

export function planetById(id, defs = localDefinitions()) {
  return defs.find(p => p.id === id) || UNKNOWN_PLANET
}

// 本地规则：命中词越长越具体，同分取靠前的星球
export function classify(label) {
  const text = String(label || '')
  if (!text) return UNKNOWN_PLANET.id
  let best = UNKNOWN_PLANET.id
  let bestScore = 0
  for (const planet of LOCAL_PLANETS) {
    const terms = TERMS[planet.id] || []
    const score = terms.reduce((n, term) => n + (text.includes(term) ? term.length : 0), 0)
    if (score > bestScore) {
      bestScore = score
      best = planet.id
    }
  }
  return best
}

// map: { label: { planet, source } }，缺项时用本地规则兜底
export function planetProgress(atlas, defs = localDefinitions(), map = {}) {
  const buckets = new Map(defs.map(p => [p.id, []]))
  for (const item of atlas) {
    const id = map[item.label]?.planet || classify(item.label)
    if (!buckets.has(id)) buckets.set(id, [])
    buckets.get(id).push(item)
  }
  return defs.map(planet => {
    const items = buckets.get(planet.id)
    const goal = planet.goal || 0
    return {
      ...planet,
      items,
      count: items.length,
      goal,
      ratio: goal ? Math.min(1, items.length / goal) : 0,
      lit: goal > 0 && items.length >= goal
    }
  })
}
