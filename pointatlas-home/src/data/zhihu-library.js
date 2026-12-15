// 知乎拓展内容库：4 个新星球 + 36 枚新印章（24 枚落在新星球，12 枚补充到已有星球）。
//
// 来源：知乎日报（daily.zhihu.com）公开接口 2026-08-15 至 2026-12-12 的条目，
//       共抓取 480 条标题、其中 70 条读取了正文与原文链接；再逐条用公开科普资料核对 fact。
// 生成日期：2026-12-13
//
// 字段与 stamp-library.js 的 STAMP_LIBRARY 一致：
//   id         稳定标识，沿用 `<星球id>-<英文短名>`
//   name       印章名称（与探索页 label 对齐）
//   planet     所属星球 id（新增 kitchen / body / material / machine，或已有 animal / plant / space / build / nature / life）
//   fact       一句真实可查的公开常识，≤40 字；不写疗效、不虚构出处
//   engraving  { motif, variant }：motif 必须存在于 lib/engraving-motifs.js 的 MOTIFS；
//              没有贴切图案时写 null（接线时需先给新星球补 MOTIF_POOL，否则会落到 unknown 的问号图案）
//
// 每条 fact 的依据、受启发的知乎问题标题 / 链接 / 作者，见 docs/知乎拓展内容.md。
// 本文件只做内容定义，不 import 任何已有模块，接线由使用方决定。

export const ZHIHU_PLANETS = [
  { id: 'kitchen', name: '厨房星球', hint: '锅碗瓢盆和餐桌上的', color: '#d05a3f', goal: 6 },
  { id: 'body', name: '身体星球', hint: '你自己身上的', color: '#a8609a', goal: 6 },
  { id: 'material', name: '材料星球', hint: '摸一摸，看它是什么做的', color: '#7f8ea3', goal: 6 },
  { id: 'machine', name: '机械星球', hint: '会转会动会跑的', color: '#a8823f', goal: 6 }
]

export const ZHIHU_STAMPS = [
  // ── 厨房星球 kitchen ──────────────────────────────────
  {
    id: 'kitchen-egg',
    name: '鸡蛋',
    planet: 'kitchen',
    fact: '鸡蛋煮久后蛋黄边缘发灰绿，是蛋白里的硫和蛋黄里的铁生成了硫化亚铁。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'kitchen-tofu',
    name: '豆腐',
    planet: 'kitchen',
    fact: '豆腐是豆浆加入盐卤或石膏等凝固剂后凝成的块。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'kitchen-yogurt',
    name: '酸奶',
    planet: 'kitchen',
    fact: '酸奶发酵时乳酸菌分解了部分乳糖，所以比牛奶更容易消化。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'kitchen-salt',
    name: '食盐',
    planet: 'kitchen',
    fact: '世界大洋海水的平均盐度约为 3.5%，晒干就能得到粗盐。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'kitchen-chili',
    name: '辣椒',
    planet: 'kitchen',
    fact: '辣椒原产美洲，明朝后期传入中国，起初只被当作观赏花。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'kitchen-coriander',
    name: '香菜',
    planet: 'kitchen',
    fact: '香菜学名芫荽，是伞形科植物，原产地中海沿岸。',
    engraving: { motif: 'umbel', variant: 1 }
  },

  // ── 身体星球 body ────────────────────────────────────
  {
    id: 'body-fingerprint',
    name: '指纹',
    planet: 'body',
    fact: '每个人的指纹纹路都不同，在胎儿期就已经形成。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'body-tooth',
    name: '牙齿',
    planet: 'body',
    fact: '牙釉质是人体最硬的组织，主要成分是羟基磷灰石。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'body-hair',
    name: '头发',
    planet: 'body',
    fact: '头发主要由角蛋白构成，每天大约长 0.3 毫米。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'body-tongue',
    name: '舌头',
    planet: 'body',
    fact: '舌头上的味蕾能分辨酸、甜、苦、咸、鲜五种基本味道。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'body-lung',
    name: '肺',
    planet: 'body',
    fact: '人有两个肺：左肺两叶，右肺三叶。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'body-earwax',
    name: '耳垢',
    planet: 'body',
    fact: '耳垢是外耳道腺体的分泌物，能粘住灰尘和小虫，还能抑制细菌。',
    engraving: { motif: null, variant: 0 }
  },

  // ── 材料星球 material ────────────────────────────────
  {
    id: 'material-stainless-steel',
    name: '不锈钢',
    planet: 'material',
    fact: '不锈钢含铬，表面会生成致密的氧化铬膜，所以不易生锈。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'material-diamond',
    name: '钻石',
    planet: 'material',
    fact: '钻石是碳的晶体，摩氏硬度为 10，但受撞击仍会碎。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'material-paper',
    name: '纸',
    planet: 'material',
    fact: '纸的主要成分是纤维素，纤维间的空隙散射光所以呈白色。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'material-glass',
    name: '玻璃',
    planet: 'material',
    fact: '普通玻璃的主要成分是二氧化硅，属于非晶态固体。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'material-polyester',
    name: '聚酯纤维',
    planet: 'material',
    fact: '聚酯纤维俗称涤纶，棉服常用它做填充物。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'material-bronze',
    name: '青铜',
    planet: 'material',
    fact: '青铜是铜和锡的合金，比纯铜更硬，也更容易铸造。',
    engraving: { motif: null, variant: 0 }
  },

  // ── 机械星球 machine ─────────────────────────────────
  {
    id: 'machine-fan',
    name: '电风扇',
    planet: 'machine',
    fact: '电风扇靠电机带动扇叶旋转，把空气推向一侧。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'machine-bicycle',
    name: '自行车',
    planet: 'machine',
    fact: '自行车靠链条和齿轮，把脚上的力传到后轮。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'machine-gear',
    name: '齿轮',
    planet: 'machine',
    fact: '齿轮靠齿与齿啮合传递动力，大齿轮带小齿轮转得更快。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'machine-bearing',
    name: '轴承',
    planet: 'machine',
    fact: '轴承让转轴与外壳之间的摩擦变小，机器才转得顺。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'machine-tire',
    name: '轮胎',
    planet: 'machine',
    fact: '轮胎表面的花纹能增加抓地力，防止打滑。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'machine-bus',
    name: '公交车',
    planet: 'machine',
    fact: '公交车的悬架弹簧和减振器能吸收路面的颠簸。',
    engraving: { motif: null, variant: 0 }
  },

  // ── 补充到已有星球 ───────────────────────────────────
  {
    id: 'animal-octopus',
    name: '章鱼',
    planet: 'animal',
    fact: '章鱼有三个心脏，血液因含血蓝蛋白而呈蓝色。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'animal-beaver',
    name: '河狸',
    planet: 'animal',
    fact: '河狸的门齿终生生长，牙釉质里含铁，颜色呈橙黄。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'plant-soybean',
    name: '大豆',
    planet: 'plant',
    fact: '大豆根部的根瘤菌，能把空气里的氮气变成植物可用的氮。',
    engraving: { motif: 'leaf', variant: 7 }
  },
  {
    id: 'plant-mushroom',
    name: '蘑菇',
    planet: 'plant',
    fact: '蘑菇是真菌不是植物，没有叶绿素，靠孢子繁殖。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'space-absolute-zero',
    name: '绝对零度',
    planet: 'space',
    fact: '绝对零度是 −273.15 ℃，是理论上能达到的最低温度。',
    engraving: { motif: 'snowflake', variant: 7 }
  },
  {
    id: 'space-venus',
    name: '金星',
    planet: 'space',
    fact: '金星表面温度约 460 ℃，大气以二氧化碳为主。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'build-yingxian-pagoda',
    name: '应县木塔',
    planet: 'build',
    fact: '应县木塔建于 1056 年，高约 67 米，全塔不用铁钉。',
    engraving: { motif: 'pagoda', variant: 7 }
  },
  {
    id: 'build-jinzhuan',
    name: '金砖',
    planet: 'build',
    fact: '天坛地面铺的金砖不是黄金，而是苏州烧制的细料方砖。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'nature-seamount',
    name: '海底平顶山',
    planet: 'nature',
    fact: '海底平顶山是火山岛被海浪削平后，沉入水下的。',
    engraving: { motif: 'mountain', variant: 7 }
  },
  {
    id: 'nature-spring',
    name: '泉水',
    planet: 'nature',
    fact: '雨水渗入地下后，从泉眼涌出地表，成了山间的溪流。',
    engraving: { motif: 'tide', variant: 7 }
  },
  {
    id: 'life-socks',
    name: '袜子',
    planet: 'life',
    fact: '袜子靠织物间的空气层保温，减少脚部热量散失。',
    engraving: { motif: null, variant: 0 }
  },
  {
    id: 'life-pencil',
    name: '铅笔',
    planet: 'life',
    fact: '铅笔芯不是铅，主要成分是石墨和黏土。',
    engraving: { motif: null, variant: 0 }
  }
]
