// 星球雕刻美术：每个星球一枚自制纹章 + 一套表面线刻参数。
// 只做前端映射，不改后端星球定义；渲染时按星球 id 取用，未知 id 落到 unknown。
//
// 字段：
//   id       星球 id，与 /api/explore/planets、本地 LOCAL_PLANETS 对齐
//   label    星球主题名，盖在邮票铭文里
//   color    兜底主色（与星球定义同值，仅在后端未返回 color 时使用）
//   ink      雕刻主线颜色（石墨调，纸面与彩色球面上都清楚）
//   accent   雕刻辅线 / 高光色（每颗星球只保留这一种低饱和强调色）
//   paper    纸面底色（接近白纸，只留一点星球色的温度）
//   surface  { style }：球面纹理风格
//   crest    { motif, variant }：纹章图案；motif 取自 lib/engraving.js 的图案库
//
// 纹章与纹理全部由本地 SVG 路径绘制，不引用外链、不依赖字体。

export const PLANET_ART = {
  animal: {
    id: 'animal',
    label: '动物',
    color: '#e8a35c',
    ink: '#3f2c1d',
    accent: '#a66b47',
    paper: '#fbf6ee',
    surface: { style: 'furrow' },
    crest: { motif: 'cicada', variant: 1 }
  },
  plant: {
    id: 'plant',
    label: '植物',
    color: '#7fb069',
    ink: '#2f3f2a',
    accent: '#718b64',
    paper: '#f6faf2',
    surface: { style: 'vein' },
    crest: { motif: 'leaf', variant: 2 }
  },
  space: {
    id: 'space',
    label: '太空',
    color: '#6c80c4',
    ink: '#28334a',
    accent: '#6f81a8',
    paper: '#f5f8fc',
    surface: { style: 'grid' },
    crest: { motif: 'dipper', variant: 3 }
  },
  build: {
    id: 'build',
    label: '建筑',
    color: '#c98b6b',
    ink: '#403026',
    accent: '#9c7458',
    paper: '#faf5f0',
    surface: { style: 'course' },
    crest: { motif: 'pagoda', variant: 4 }
  },
  nature: {
    id: 'nature',
    label: '自然',
    color: '#5fa8a0',
    ink: '#243b39',
    accent: '#638a83',
    paper: '#f4f9f7',
    surface: { style: 'contour' },
    crest: { motif: 'mountain', variant: 5 }
  },
  life: {
    id: 'life',
    label: '生活',
    color: '#d9a441',
    ink: '#403520',
    accent: '#9b8148',
    paper: '#fbf7eb',
    surface: { style: 'guilloche' },
    crest: { motif: 'stamp', variant: 6 }
  },
  unknown: {
    id: 'unknown',
    label: '未名',
    color: '#9aa7b8',
    ink: '#3b4757',
    accent: '#8897aa',
    paper: '#f4f8fb',
    surface: { style: 'fog' },
    crest: { motif: 'question', variant: 0 }
  },

  // 花时记美术包：24 花信 + 六大功效分组（清热 / 理气 / 活血 / 止血 / 止咳平喘 / 养心安神）
  huaxin: {
    id: 'huaxin',
    label: '花信',
    color: '#d98aa5',
    ink: '#40282f',
    accent: '#a8687b',
    paper: '#fcf5f7',
    surface: { style: 'contour' },
    crest: { motif: 'plum', variant: 1 }
  },
  qingre: {
    id: 'qingre',
    label: '清热',
    color: '#4f9d8b',
    ink: '#1f3a34',
    accent: '#5b8c7e',
    paper: '#f2f8f6',
    surface: { style: 'grid' },
    crest: { motif: 'daisy', variant: 2 }
  },
  liqi: {
    id: 'liqi',
    label: '理气',
    color: '#8fa0d9',
    ink: '#2a3050',
    accent: '#7283b8',
    paper: '#f5f7fc',
    surface: { style: 'guilloche' },
    crest: { motif: 'jasmine', variant: 3 }
  },
  huoxue: {
    id: 'huoxue',
    label: '活血',
    color: '#c9667a',
    ink: '#40202a',
    accent: '#a45a68',
    paper: '#fbf4f5',
    surface: { style: 'furrow' },
    crest: { motif: 'funnel', variant: 4 }
  },
  zhixue: {
    id: 'zhixue',
    label: '止血',
    color: '#9a8f6b',
    ink: '#35311f',
    accent: '#857b58',
    paper: '#faf8f1',
    surface: { style: 'course' },
    crest: { motif: 'spike', variant: 5 }
  },
  zhike: {
    id: 'zhike',
    label: '止咳',
    color: '#6fa3c7',
    ink: '#1f3342',
    accent: '#5f8aa8',
    paper: '#f3f8fb',
    surface: { style: 'vein' },
    crest: { motif: 'camellia', variant: 6 }
  },
  anshen: {
    id: 'anshen',
    label: '安神',
    color: '#9b86c9',
    ink: '#2e2747',
    accent: '#8171a8',
    paper: '#f7f5fc',
    surface: { style: 'fog' },
    crest: { motif: 'globular', variant: 7 }
  }
}

export const PLANET_ART_IDS = Object.keys(PLANET_ART)

export function planetArt(id) {
  return PLANET_ART[id] || PLANET_ART.unknown
}
