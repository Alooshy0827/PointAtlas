// 预置内容库：6 个主题 × 6 条，共 36 条真实可查的常见事物。
// 每条只有公开常识（自然、科学、建筑、生活），不虚构答主、知乎出处或文献引用。
// 演示入口：?seed=gallery（无真实数据时注入，见 store/home.js）。
//
// 字段：
//   id         稳定标识，供页面与文档引用
//   name       印章名称（与探索页 label 对齐）
//   planet     所属星球 id（animal/plant/space/build/nature/life）
//   fact       一句真实常识，≤40 字
//   engraving  { motif, variant }：雕刻参数；motif 对应 lib/engraving.js 图案库
//
// 同一条目在任何一次渲染里都得到同一幅线刻：图案由 planet + name 的哈希决定，
// 这里的 motif/variant 只是把该名称锁定到最贴切的图案。

export const STAMP_THEMES = [
  { id: 'animal', name: '动物' },
  { id: 'plant', name: '植物' },
  { id: 'space', name: '太空' },
  { id: 'build', name: '建筑' },
  { id: 'nature', name: '自然' },
  { id: 'life', name: '生活' }
]

export const STAMP_LIBRARY = [
  // 动物
  {
    id: 'animal-cicada-shell',
    name: '蝉蜕',
    planet: 'animal',
    fact: '蝉蜕是蝉的若虫羽化后留下的空壳，可以入药。',
    engraving: { motif: 'cicada', variant: 1 }
  },
  {
    id: 'animal-bee',
    name: '蜜蜂',
    planet: 'animal',
    fact: '蜜蜂用“8 字舞”告诉同伴蜜源的方向。',
    engraving: { motif: 'bee', variant: 2 }
  },
  {
    id: 'animal-penguin',
    name: '企鹅',
    planet: 'animal',
    fact: '企鹅是鸟，翅膀演化成鳍状肢，善游泳但不会飞。',
    engraving: { motif: 'penguin', variant: 3 }
  },
  {
    id: 'animal-goose',
    name: '大雁',
    planet: 'animal',
    fact: '大雁排成“人”字或“一”字飞，可以减少空气阻力。',
    engraving: { motif: 'goose', variant: 4 }
  },
  {
    id: 'animal-spider',
    name: '蜘蛛',
    planet: 'animal',
    fact: '蜘蛛不是昆虫，有八条腿，身体分头胸部和腹部。',
    engraving: { motif: 'spider', variant: 5 }
  },
  {
    id: 'animal-whale',
    name: '鲸',
    planet: 'animal',
    fact: '鲸用肺呼吸，浮出水面换气时会喷出水雾。',
    engraving: { motif: 'whale', variant: 6 }
  },

  // 植物
  {
    id: 'plant-ginkgo',
    name: '银杏叶',
    planet: 'plant',
    fact: '银杏是“活化石”，扇形叶子在秋天会变成金黄色。',
    engraving: { motif: 'ginkgo', variant: 1 }
  },
  {
    id: 'plant-dandelion',
    name: '蒲公英',
    planet: 'plant',
    fact: '蒲公英种子带着冠毛，靠风飘到远处生根。',
    engraving: { motif: 'dandelion', variant: 2 }
  },
  {
    id: 'plant-lotus-leaf',
    name: '荷叶',
    planet: 'plant',
    fact: '荷叶表面布满微小凸起，水珠滚落时会带走灰尘。',
    engraving: { motif: 'lotus', variant: 3 }
  },
  {
    id: 'plant-tree-rings',
    name: '年轮',
    planet: 'plant',
    fact: '树木的年轮通常一圈代表一年的生长。',
    engraving: { motif: 'rings', variant: 4 }
  },
  {
    id: 'plant-pinecone',
    name: '松果',
    planet: 'plant',
    fact: '松果鳞片遇湿闭合、干燥张开，帮助散播种子。',
    engraving: { motif: 'pinecone', variant: 5 }
  },
  {
    id: 'plant-bamboo',
    name: '竹子',
    planet: 'plant',
    fact: '竹子是禾本科植物，茎中空有节，长得很快。',
    engraving: { motif: 'bamboo', variant: 6 }
  },

  // 太空
  {
    id: 'space-big-dipper',
    name: '北斗七星',
    planet: 'space',
    fact: '北斗七星属大熊座，斗口连线可以指向北极星。',
    engraving: { motif: 'dipper', variant: 1 }
  },
  {
    id: 'space-solar-eclipse',
    name: '日食',
    planet: 'space',
    fact: '日食发生时，月亮运行到太阳和地球之间。',
    engraving: { motif: 'eclipse', variant: 2 }
  },
  {
    id: 'space-moon-phase',
    name: '月相',
    planet: 'space',
    fact: '月相变化来自太阳照亮月球可见部分的角度不同。',
    engraving: { motif: 'moon', variant: 3 }
  },
  {
    id: 'space-meteor',
    name: '流星',
    planet: 'space',
    fact: '流星是尘粒进入大气层摩擦燃烧发出的光。',
    engraving: { motif: 'meteor', variant: 4 }
  },
  {
    id: 'space-saturn',
    name: '土星',
    planet: 'space',
    fact: '土星环主要由冰块和岩石碎片组成。',
    engraving: { motif: 'saturn', variant: 5 }
  },
  {
    id: 'space-milky-way',
    name: '银河',
    planet: 'space',
    fact: '银河是我们从内部看到的银河系盘面。',
    engraving: { motif: 'galaxy', variant: 6 }
  },

  // 建筑
  {
    id: 'build-mortise-tenon',
    name: '榫卯',
    planet: 'build',
    fact: '榫卯不用钉子，靠木构件的凹凸咬合连接。',
    engraving: { motif: 'mortise', variant: 1 }
  },
  {
    id: 'build-dougong',
    name: '斗拱',
    planet: 'build',
    fact: '斗拱把屋顶的重量层层传递到立柱上。',
    engraving: { motif: 'bracket', variant: 2 }
  },
  {
    id: 'build-sundial',
    name: '日晷',
    planet: 'build',
    fact: '日晷靠晷针的影子随太阳移动来指示时刻。',
    engraving: { motif: 'sundial', variant: 3 }
  },
  {
    id: 'build-zhaozhou-bridge',
    name: '赵州桥',
    planet: 'build',
    fact: '赵州桥建于隋代，是现存最早的敞肩石拱桥之一。',
    engraving: { motif: 'arch', variant: 4 }
  },
  {
    id: 'build-ridge-beast',
    name: '屋脊兽',
    planet: 'build',
    fact: '古建筑屋脊上的小兽叫脊兽，数目与建筑等级有关。',
    engraving: { motif: 'ridgebeast', variant: 5 }
  },
  {
    id: 'build-horse-head-wall',
    name: '马头墙',
    planet: 'build',
    fact: '徽派建筑的马头墙高出屋顶，可以防火隔火。',
    engraving: { motif: 'gablewall', variant: 6 }
  },

  // 自然
  {
    id: 'nature-rainbow',
    name: '彩虹',
    planet: 'nature',
    fact: '彩虹是阳光在水滴中折射、反射后形成的色带。',
    engraving: { motif: 'rainbow', variant: 1 }
  },
  {
    id: 'nature-stalactite',
    name: '钟乳石',
    planet: 'nature',
    fact: '钟乳石由含碳酸钙的水滴长期沉积形成。',
    engraving: { motif: 'stalactite', variant: 2 }
  },
  {
    id: 'nature-volcano',
    name: '火山',
    planet: 'nature',
    fact: '火山喷发是地下岩浆沿通道喷出地表。',
    engraving: { motif: 'volcano', variant: 3 }
  },
  {
    id: 'nature-tide',
    name: '潮汐',
    planet: 'nature',
    fact: '潮汐主要由月球和太阳的引力引起。',
    engraving: { motif: 'tide', variant: 4 }
  },
  {
    id: 'nature-snowflake',
    name: '雪花',
    planet: 'nature',
    fact: '雪花多呈六角形，源于水分子的结晶结构。',
    engraving: { motif: 'snowflake', variant: 5 }
  },
  {
    id: 'nature-amber',
    name: '琥珀',
    planet: 'nature',
    fact: '琥珀是远古树脂埋藏地下后石化形成的。',
    engraving: { motif: 'amber', variant: 6 }
  },

  // 生活
  {
    id: 'life-postage-stamp',
    name: '邮票',
    planet: 'life',
    fact: '世界上第一枚邮票是 1840 年英国发行的“黑便士”。',
    engraving: { motif: 'stamp', variant: 1 }
  },
  {
    id: 'life-abacus',
    name: '算盘',
    planet: 'life',
    fact: '算盘是中国传统计算工具，靠拨动算珠计数。',
    engraving: { motif: 'abacus', variant: 2 }
  },
  {
    id: 'life-compass',
    name: '指南针',
    planet: 'life',
    fact: '指南针利用磁针受地磁场作用来指示方向。',
    engraving: { motif: 'compass', variant: 3 }
  },
  {
    id: 'life-key',
    name: '钥匙',
    planet: 'life',
    fact: '钥匙的齿形与锁芯弹子对应，转动才能开锁。',
    engraving: { motif: 'key', variant: 4 }
  },
  {
    id: 'life-hourglass',
    name: '沙漏',
    planet: 'life',
    fact: '沙漏靠细沙匀速下落来计量一段时间。',
    engraving: { motif: 'hourglass', variant: 5 }
  },
  {
    id: 'life-thermometer',
    name: '温度计',
    planet: 'life',
    fact: '温度计利用液体热胀冷缩来显示温度变化。',
    engraving: { motif: 'thermometer', variant: 6 }
  }
]

import { FLOWER_LIBRARY } from './flower-library.js'

const BY_NAME = new Map(STAMP_LIBRARY.map(entry => [entry.name, entry]))
const BY_ID = new Map(STAMP_LIBRARY.map(entry => [entry.id, entry]))
// 花信与专注花内容库（72 条）共用同一张查找表，星球归属以内容库为准
for (const entry of FLOWER_LIBRARY) {
  if (!BY_NAME.has(entry.name)) BY_NAME.set(entry.name, entry)
  if (!BY_ID.has(entry.id)) BY_ID.set(entry.id, entry)
}

export function stampEntry(nameOrId) {
  const key = String(nameOrId || '').trim()
  return BY_NAME.get(key) || BY_ID.get(key) || null
}

export function stampFact(nameOrId) {
  return stampEntry(nameOrId)?.fact || ''
}

export function stampEngravingFor(nameOrId) {
  return stampEntry(nameOrId)?.engraving || null
}

// 36 枚印章图标：文件与内容库 id 同名（256×256、纸底 #FCF8EE 的风格化小图）。
// 单枚只有 1.5–5.7 kB，默认会被内联进 JS（整包多出约 113 kB）；?no-inline 让它们各自成文件、按需加载。
const ICONS = import.meta.glob('../assets/stamps/*.png', { eager: true, import: 'default', query: '?no-inline' })

export function stampIcon(nameOrId) {
  const entry = stampEntry(nameOrId)
  return entry ? ICONS[`../assets/stamps/${entry.id}.png`] || '' : ''
}

// ---------------------------------------------------------------------------
// 花邮票（花时记美术包）：66 枚，id 与 public/stamps/paper/<id>.png 同名。
// 实体纸票资源已按 300×400、透明齿孔、调色板 PNG 生成，与 36 枚内容库同规格；
// 花没有 src/assets/stamps/<id>.png 图标，stampIcon() 对花返回空串，照片走 stampPhoto()。
// 数量随 FLOWER_LIBRARY 自动变化：已删除 6 枚有毒/成瘾花（hx03、hx04、hx24、f20、f35、f36）。
// ---------------------------------------------------------------------------

// 花主题：id 与 planets.js 里 7 个花星球一致，供邮票池按主题筛选花邮票。
export const FLOWER_THEMES = [
  { id: 'huaxin', name: '花信' },
  { id: 'qingre', name: '清热' },
  { id: 'liqi', name: '理气' },
  { id: 'huoxue', name: '活血' },
  { id: 'zhixue', name: '止血' },
  { id: 'zhike', name: '止咳' },
  { id: 'anshen', name: '安神' }
]

// 邮票池全集：36 枚内容库 + 66 枚花，共 102 条。邮票册与全屏舞台应遍历它。
export const STAMP_ENTRIES = [...STAMP_LIBRARY, ...FLOWER_LIBRARY]

// 主题全集：6 个内容库主题 + 7 个花主题。
export const STAMP_THEMES_ALL = [...STAMP_THEMES, ...FLOWER_THEMES]

// 实体纸票地址（相对 base）：public/stamps/paper/<id>.png，300×400、3:4、透明齿孔。
export function stampPaper(nameOrId) {
  const entry = stampEntry(nameOrId)
  if (!entry) return ''
  const base = import.meta.env.BASE_URL || './'
  return `${base}stamps/paper/${entry.id}.png`
}
