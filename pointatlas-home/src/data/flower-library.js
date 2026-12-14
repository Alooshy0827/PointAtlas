// 花信与专注花印章：24 枚二十四番花信 + 48 枚花类中药，由花时记美术包接入。
// 图片是本地打包的雕版线网风格化照片；出处、作者与许可逐条写在 credit 里，
// CC BY / CC BY-SA 素材必须保留署名与修改说明，BY-SA 还需相同方式共享。
//
// 字段：
//   id         与美术包图片同名（hx01..hx24、f01..f48）
//   name       印章名称
//   planet     所属星球 id（huaxin / qingre / liqi / huoxue / zhixue / zhike / anshen）
//   fact       一句公开常识，≤40 字；不写疗效、不虚构出处
//   engraving  { motif, variant }：无照片时的线刻图案
//   photo      相对 src/assets/flowers 的图片路径
//   credit     { species, author, license, licenseUrl, url, note }

const PHOTOS = import.meta.glob('../assets/flowers/*/*.png', { eager: true, import: 'default' })

function photoUrl(file) {
  return PHOTOS[`../assets/flowers/${file}`] || ''
}

export const FLOWER_LIBRARY = [
  {
    id: 'hx01',
    name: '梅花',
    planet: 'huaxin',
    fact: '小寒一候的花信是梅花，冬末先花后叶，花五瓣。',
    engraving: { motif: 'plum', variant: 1 },
    photo: photoUrl('hx/hx01.png'),
    credit: {
      species: 'Prunus mume',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/199138404',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx02',
    name: '山茶花',
    planet: 'huaxin',
    fact: '小寒二候的花信是山茶花，花瓣层层叠叠，冬春开放。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('hx/hx02.png'),
    credit: {
      species: 'Camellia japonica',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/161393320',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx03',
    name: '水仙',
    planet: 'huaxin',
    fact: '小寒三候的花信是水仙，鳞茎水培就能开花。',
    engraving: { motif: 'jasmine', variant: 3 },
    photo: photoUrl('hx/hx03.png'),
    credit: {
      species: 'Narcissus tazetta',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/106242738',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx04',
    name: '瑞香',
    planet: 'huaxin',
    fact: '大寒一候的花信是瑞香，头状花序有浓香。',
    engraving: { motif: 'umbel', variant: 4 },
    photo: photoUrl('hx/hx04.png'),
    credit: {
      species: 'Daphne odora',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/207974284',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx05',
    name: '春兰',
    planet: 'huaxin',
    fact: '大寒二候的花信是兰花，图中为春兰，一茎一花。',
    engraving: { motif: 'leaf', variant: 5 },
    photo: photoUrl('hx/hx05.png'),
    credit: {
      species: 'Cymbidium goeringii',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/219048322',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx06',
    name: '山矾',
    planet: 'huaxin',
    fact: '大寒三候的花信是山矾，白色小花簇生于枝头。',
    engraving: { motif: 'umbel', variant: 6 },
    photo: photoUrl('hx/hx06.png'),
    credit: {
      species: 'Symplocos sumuntia',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/286145800',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx07',
    name: '迎春花',
    planet: 'huaxin',
    fact: '立春一候的花信是迎春花，先花后叶，早春开黄花。',
    engraving: { motif: 'jasmine', variant: 7 },
    photo: photoUrl('hx/hx07.png'),
    credit: {
      species: 'Jasminum nudiflorum',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/199138453',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx08',
    name: '樱桃',
    planet: 'huaxin',
    fact: '立春二候的花信是樱桃，白花五瓣，花后结樱桃。',
    engraving: { motif: 'plum', variant: 8 },
    photo: photoUrl('hx/hx08.png'),
    credit: {
      species: 'Prunus avium',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/41672762',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx09',
    name: '玉兰',
    planet: 'huaxin',
    fact: '立春三候的花信是望春，图中为玉兰，花朵直立如杯。',
    engraving: { motif: 'camellia', variant: 9 },
    photo: photoUrl('hx/hx09.png'),
    credit: {
      species: 'Magnolia denudata',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/272646259',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx10',
    name: '油菜花',
    planet: 'huaxin',
    fact: '雨水一候的花信是菜花，图中为油菜花，四瓣黄花开成片。',
    engraving: { motif: 'umbel', variant: 10 },
    photo: photoUrl('hx/hx10.png'),
    credit: {
      species: 'Brassica napus',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/36005151',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx11',
    name: '杏花',
    planet: 'huaxin',
    fact: '雨水二候的花信是杏花，粉白五瓣，先叶开放。',
    engraving: { motif: 'plum', variant: 11 },
    photo: photoUrl('hx/hx11.png'),
    credit: {
      species: 'Prunus armeniaca',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/41891075',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx12',
    name: '李花',
    planet: 'huaxin',
    fact: '雨水三候的花信是李花，图中为欧洲李，白花成簇。',
    engraving: { motif: 'plum', variant: 12 },
    photo: photoUrl('hx/hx12.png'),
    credit: {
      species: 'Prunus domestica',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/60286046',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx13',
    name: '桃花',
    planet: 'huaxin',
    fact: '惊蛰一候的花信是桃花，粉色五瓣，先叶开放。',
    engraving: { motif: 'plum', variant: 13 },
    photo: photoUrl('hx/hx13.png'),
    credit: {
      species: 'Prunus persica',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/269048273',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx14',
    name: '棣棠',
    planet: 'huaxin',
    fact: '惊蛰二候的花信是棠梨，图中为棣棠，黄花单生于枝端。',
    engraving: { motif: 'daisy', variant: 14 },
    photo: photoUrl('hx/hx14.png'),
    credit: {
      species: 'Kerria japonica',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/201502361',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx15',
    name: '蔷薇',
    planet: 'huaxin',
    fact: '惊蛰三候的花信是蔷薇，小花成簇，枝上有皮刺。',
    engraving: { motif: 'umbel', variant: 15 },
    photo: photoUrl('hx/hx15.png'),
    credit: {
      species: 'Rosa multiflora',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/48121356',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx16',
    name: '海棠',
    planet: 'huaxin',
    fact: '春分一候的花信是海棠，图中为湖北海棠，花粉白成簇。',
    engraving: { motif: 'plum', variant: 16 },
    photo: photoUrl('hx/hx16.png'),
    credit: {
      species: 'Malus hupehensis',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/355788002',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx17',
    name: '梨花',
    planet: 'huaxin',
    fact: '春分二候的花信是梨花，图中为沙梨，白花五瓣。',
    engraving: { motif: 'plum', variant: 17 },
    photo: photoUrl('hx/hx17.png'),
    credit: {
      species: 'Pyrus pyrifolia',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/367606274',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx18',
    name: '紫玉兰',
    planet: 'huaxin',
    fact: '春分三候的花信是木兰，图中为紫玉兰，花被片紫色。',
    engraving: { motif: 'camellia', variant: 18 },
    photo: photoUrl('hx/hx18.png'),
    credit: {
      species: 'Magnolia liliiflora',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/263704614',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx19',
    name: '泡桐',
    planet: 'huaxin',
    fact: '清明一候的花信是桐花，图中为泡桐，紫花呈钟状。',
    engraving: { motif: 'funnel', variant: 19 },
    photo: photoUrl('hx/hx19.png'),
    credit: {
      species: 'Paulownia tomentosa',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/115988253',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx20',
    name: '麦花',
    planet: 'huaxin',
    fact: '清明二候的花信是麦花，小麦的花很小，靠风传粉。',
    engraving: { motif: 'spike', variant: 20 },
    photo: photoUrl('hx/hx20.png'),
    credit: {
      species: 'Triticum aestivum',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/26851100',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx21',
    name: '柳花',
    planet: 'huaxin',
    fact: '清明三候的花信是柳花，垂柳的花序细长下垂。',
    engraving: { motif: 'spike', variant: 21 },
    photo: photoUrl('hx/hx21.png'),
    credit: {
      species: 'Salix babylonica',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/406655271',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx22',
    name: '芍药',
    planet: 'huaxin',
    fact: '谷雨一候的花信是牡丹，图中为芍药，花朵大而艳。',
    engraving: { motif: 'camellia', variant: 22 },
    photo: photoUrl('hx/hx22.png'),
    credit: {
      species: 'Paeonia lactiflora',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/376014961',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx23',
    name: '蔷薇莓',
    planet: 'huaxin',
    fact: '谷雨二候的花信是荼蘼，图中为蔷薇莓，白花五瓣。',
    engraving: { motif: 'plum', variant: 23 },
    photo: photoUrl('hx/hx23.png'),
    credit: {
      species: 'Rubus rosifolius',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/75338026',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'hx24',
    name: '楝花',
    planet: 'huaxin',
    fact: '谷雨三候的花信是楝花，淡紫色小花成圆锥花序。',
    engraving: { motif: 'umbel', variant: 24 },
    photo: photoUrl('hx/hx24.png'),
    credit: {
      species: 'Melia azedarach',
      author: '',
      license: 'CC0',
      licenseUrl: 'https://creativecommons.org/publicdomain/zero/1.0/',
      url: 'https://www.inaturalist.org/observations/271044830',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f01',
    name: '金银花',
    planet: 'qingre',
    fact: '金银花一蒂双花，初开白色，后变黄色。',
    engraving: { motif: 'umbel', variant: 1 },
    photo: photoUrl('fx/f01.png'),
    credit: {
      species: 'Lonicera japonica',
      author: 'Forest & Kim Starr',
      license: 'CC BY 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Starr_990105-2918_Lonicera_japonica.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f02',
    name: '栀子花',
    planet: 'qingre',
    fact: '栀子花白色六瓣，果实可作天然黄色染料。',
    engraving: { motif: 'jasmine', variant: 2 },
    photo: photoUrl('fx/f02.png'),
    credit: {
      species: 'Gardenia jasminoides',
      author: '貘',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'http://creativecommons.org/licenses/by-sa/3.0/',
      url: 'https://commons.wikimedia.org/wiki/File:Gardenia_jasminoides_flower-2.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f03',
    name: '野菊花',
    planet: 'qingre',
    fact: '野菊花是菊科的小黄菊，秋天开在田野路边。',
    engraving: { motif: 'daisy', variant: 3 },
    photo: photoUrl('fx/f03.png'),
    credit: {
      species: 'Chrysanthemum indicum',
      author: 'Joydeep',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Chrysanthemum_indicum_11012013.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f04',
    name: '密蒙花',
    planet: 'qingre',
    fact: '密蒙花的花穗细碎如米，也被用来染黄色。',
    engraving: { motif: 'spike', variant: 4 },
    photo: photoUrl('fx/f04.png'),
    credit: {
      species: 'Buddleja officinalis',
      author: 'Salix',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Buddleja_officinalis_in_Jardin_des_Plantes_03.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f05',
    name: '葛花',
    planet: 'qingre',
    fact: '葛花是豆科葛藤的花，紫蝶形花成串开放。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f05.png'),
    credit: {
      species: 'Pueraria montana',
      author: 'M108t',
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:White_flower_of_Pueraria_montana_in_Ishigaki_Island.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f06',
    name: '鱼腥草',
    planet: 'qingre',
    fact: '鱼腥草四片白色苞片托着一穗黄花，有鱼腥味。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f06.png'),
    credit: {
      species: 'Houttuynia cordata',
      author: 'Agnieszka Kwiecień, Nova',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Houttuynia_cordata_Pstrolistka_sercowata_2009-07-11_02.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f07',
    name: '蒲公英花',
    planet: 'qingre',
    fact: '蒲公英花是黄色头状花序，种子带冠毛随风飘散。',
    engraving: { motif: 'daisy', variant: 7 },
    photo: photoUrl('fx/f07.png'),
    credit: {
      species: 'Taraxacum mongolicum',
      author: '阿橋花譜 HQ Flower Guide',
      license: 'CC BY-SA 2.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/2.0',
      url: 'https://commons.wikimedia.org/wiki/File:%E8%92%B2%E5%85%AC%E8%8B%B1_Taraxacum_mongolicum_(%E9%A6%99%E6%B8%AF%E8%8D%83%E7%81%A3%E8%80%81%E5%9C%8D%E4%B8%AD%E8%97%A5%E5%9C%92_Lo-Wai_Chinese_Herb_Garden,_Hong_Kong).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f08',
    name: '垂盆草',
    planet: 'qingre',
    fact: '垂盆草开五瓣小黄花，常长在石缝和墙头。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f08.png'),
    credit: {
      species: 'Sedum sarmentosum',
      author: 'the swamp ass',
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Sedum_sarmentosum_flower_(01).jpeg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f09',
    name: '玫瑰花',
    planet: 'liqi',
    fact: '玫瑰花紫红重瓣，枝上有密刺，香气浓烈。',
    engraving: { motif: 'camellia', variant: 1 },
    photo: photoUrl('fx/f09.png'),
    credit: {
      species: 'Rosa rugosa',
      author: 'Uwe W.',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Male_Eristalis_tenax_in_a_Rosa_rugosa_flower.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f10',
    name: '厚朴花',
    planet: 'liqi',
    fact: '厚朴花白色花瓣厚实，花蕾与树皮都可入药。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('fx/f10.png'),
    credit: {
      species: 'Magnolia officinalis',
      author: 'Lazaregagnidze',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Magnolia_officinalis_Houpu_Magnolia_%E1%83%A1%E1%83%90%E1%83%9B%E1%83%99%E1%83%A3%E1%83%A0%E1%83%9C%E1%83%90%E1%83%9A%E1%83%9D_%E1%83%9B%E1%83%90%E1%83%92%E1%83%9C%E1%83%9D%E1%83%9A%E1%83%98%E1%83%90_(2).JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f11',
    name: '佛手花',
    planet: 'liqi',
    fact: '佛手花白色五瓣，果实形似手指，故名佛手。',
    engraving: { motif: 'plum', variant: 3 },
    photo: photoUrl('fx/f11.png'),
    credit: {
      species: 'Citrus medica',
      author: 'H. Zell',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Citrus_medica_001.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f12',
    name: '绿萼梅',
    planet: 'liqi',
    fact: '绿萼梅是梅花的变种，花萼绿色，花白清香。',
    engraving: { motif: 'plum', variant: 4 },
    photo: photoUrl('fx/f12.png'),
    credit: {
      species: 'Prunus mume',
      author: 'Laitche',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Flowers_of_Prunus_mume_(Armenaca_mume_%E2%80%98Bumpi%E2%80%99)_at_Nagai_Botanical_Garden,_February_2024_-_5452.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f13',
    name: '丁香',
    planet: 'liqi',
    fact: '丁香既是木犀科的观赏花，也指桃金娘科的香料。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f13.png'),
    credit: {
      species: 'Syringa（丁香属）',
      author: 'Shotstars',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Syringa_white_flower.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f14',
    name: '旋覆花',
    planet: 'liqi',
    fact: '旋覆花黄色舌状花，外圈花瓣旋着展开。',
    engraving: { motif: 'daisy', variant: 6 },
    photo: photoUrl('fx/f14.png'),
    credit: {
      species: 'Inula japonica',
      author: 'Qwert1234',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Inula_britannica_subsp._japonica_1.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f15',
    name: '茉莉花',
    planet: 'liqi',
    fact: '茉莉花白色重瓣，夏夜香气最浓，可窨茶。',
    engraving: { motif: 'jasmine', variant: 7 },
    photo: photoUrl('fx/f15.png'),
    credit: {
      species: 'Jasminum sambac',
      author: 'PapiPijuan',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Jasminum_sambac_Flower.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f16',
    name: '素馨花',
    planet: 'liqi',
    fact: '素馨花白色六瓣，枝条柔蔓，是常见的香花。',
    engraving: { motif: 'jasmine', variant: 8 },
    photo: photoUrl('fx/f16.png'),
    credit: {
      species: 'Jasminum grandiflorum',
      author: 'Forest and Kim Starr',
      license: 'CC BY 3.0 us',
      licenseUrl: 'https://creativecommons.org/licenses/by/3.0/us/deed.en',
      url: 'https://commons.wikimedia.org/wiki/File:Starr-090806-3870-Jasminum_grandiflorum-flower-Wailuku-Maui_(24344589153).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f17',
    name: '红花',
    planet: 'huoxue',
    fact: '红花是橘红色管状花，晒干后可作染料。',
    engraving: { motif: 'umbel', variant: 1 },
    photo: photoUrl('fx/f17.png'),
    credit: {
      species: 'Carthamus tinctorius',
      author: '阿橋 HQ',
      license: 'CC BY-SA 2.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/2.0',
      url: 'https://commons.wikimedia.org/wiki/File:%E7%B4%85%E8%8A%B1_Carthamus_tinctorius_-%E9%A6%99%E6%B8%AF%E8%8A%B1%E5%B1%95_Hong_Kong_Flower_Show-_(9247118468).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f18',
    name: '月季花',
    planet: 'huoxue',
    fact: '月季花月月都能开，红色花瓣层层叠叠。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('fx/f18.png'),
    credit: {
      species: 'Rosa chinensis',
      author: 'Zennora Brna',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Flowers_of_Rosa_chinensis.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f19',
    name: '凌霄花',
    planet: 'huoxue',
    fact: '凌霄花橙红色漏斗状，攀援高枝而开。',
    engraving: { motif: 'funnel', variant: 3 },
    photo: photoUrl('fx/f19.png'),
    credit: {
      species: 'Campsis grandiflora',
      author: 'Prenn',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Campsis_grandiflora_06.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f20',
    name: '凤仙花',
    planet: 'huoxue',
    fact: '凤仙花的花瓣可以染指甲，所以也叫指甲花。',
    engraving: { motif: 'plum', variant: 4 },
    photo: photoUrl('fx/f20.png'),
    credit: {
      species: 'Impatiens balsamina',
      author: 'Cbaile19',
      license: 'CC0',
      licenseUrl: 'http://creativecommons.org/publicdomain/zero/1.0/deed.en',
      url: 'https://commons.wikimedia.org/wiki/File:Impatiens_balsamina_2019-07-23_Beechview_03.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f21',
    name: '益母草',
    planet: 'huoxue',
    fact: '益母草开紫红色轮伞花序，茎四棱形。',
    engraving: { motif: 'spike', variant: 5 },
    photo: photoUrl('fx/f21.png'),
    credit: {
      species: 'Leonurus japonicus',
      author: 'Harry Rose from South West Rocks, Australia',
      license: 'CC BY 2.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/2.0',
      url: 'https://commons.wikimedia.org/wiki/File:Leonurus_japonicus_flowerhead5_(14630748794).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f22',
    name: '泽兰',
    planet: 'huoxue',
    fact: '泽兰开白色小穗，茎方形有棱，叶对生。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f22.png'),
    credit: {
      species: 'Lycopus lucidus',
      author: 'Dalgial',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Lycopus_lucidus_2.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f23',
    name: '伸筋草',
    planet: 'huoxue',
    fact: '伸筋草是石松类植物，孢子叶穗直立如松针。',
    engraving: { motif: 'spike', variant: 7 },
    photo: photoUrl('fx/f23.png'),
    credit: {
      species: 'Lycopodium japonicum',
      author: 'Carlquist, Sherwin John, 1930-2021',
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:(Waldsteinia_ternata_and_Lycopodium_japonicum_in_Mount_Norikura,_Japan)_-_DPLA_-_0cdbef1f4e530c0cfd9e0c49081c1d31.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f24',
    name: '紫荆花',
    planet: 'huoxue',
    fact: '紫荆花紫红色蝶形花，簇生在老枝上。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f24.png'),
    credit: {
      species: 'Cercis chinensis',
      author: 'Fanghong',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'http://creativecommons.org/licenses/by-sa/3.0/',
      url: 'https://commons.wikimedia.org/wiki/File:CercisChinensisFlowers3.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f25',
    name: '槐花',
    planet: 'zhixue',
    fact: '槐花黄白色蝶形花成穗，夏季开满树冠。',
    engraving: { motif: 'spike', variant: 1 },
    photo: photoUrl('fx/f25.png'),
    credit: {
      species: 'Styphnolobium japonicum',
      author: 'SAplants',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Styphnolobium_japonicum_5Dsr_1969.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f26',
    name: '鸡冠花',
    planet: 'zhixue',
    fact: '鸡冠花的花序扁平如鸡冠，颜色鲜艳。',
    engraving: { motif: 'spike', variant: 2 },
    photo: photoUrl('fx/f26.png'),
    credit: {
      species: 'Celosia cristata',
      author: 'Sarbjit Bahga',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Celosia_cristata_(Cockscomb)_Flower_in_Chandigarh_-3.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f27',
    name: '荠菜花',
    planet: 'zhixue',
    fact: '荠菜花白色小花成总状花序，角果像小爱心。',
    engraving: { motif: 'spike', variant: 3 },
    photo: photoUrl('fx/f27.png'),
    credit: {
      species: 'Capsella bursa-pastoris',
      author: 'Juan Carlos Fonseca Mata',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Capsella_bursa-pastoris_(Brassicaceae).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f28',
    name: '白茅花',
    planet: 'zhixue',
    fact: '白茅花白色穗状花序，柔毛如絮。',
    engraving: { motif: 'spike', variant: 4 },
    photo: photoUrl('fx/f28.png'),
    credit: {
      species: 'Imperata cylindrica',
      author: 'Harry Rose from South West Rocks, Australia',
      license: 'CC BY 2.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/2.0',
      url: 'https://commons.wikimedia.org/wiki/File:Imperata_cylindrica_flowerhead2_(8232609067).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f29',
    name: '木槿花',
    planet: 'zhixue',
    fact: '木槿花朝开暮落，所以又叫朝开暮落花。',
    engraving: { motif: 'camellia', variant: 5 },
    photo: photoUrl('fx/f29.png'),
    credit: {
      species: 'Hibiscus syriacus',
      author: 'Gmihail at Serbian Wikipedia',
      license: 'CC BY-SA 3.0 rs',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0/rs/deed.en',
      url: 'https://commons.wikimedia.org/wiki/File:Hibiscus_syriacus_pink_flower.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f30',
    name: '荷花',
    planet: 'zhixue',
    fact: '荷花花大色艳，地下茎就是莲藕。',
    engraving: { motif: 'camellia', variant: 6 },
    photo: photoUrl('fx/f30.png'),
    credit: {
      species: 'Nelumbo nucifera',
      author: 'Peripitus',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Nelumno_nucifera_open_flower_-_botanic_garden_adelaide2.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f31',
    name: '蚕豆花',
    planet: 'zhixue',
    fact: '蚕豆花白色带紫斑，豆荚肥厚。',
    engraving: { motif: 'umbel', variant: 7 },
    photo: photoUrl('fx/f31.png'),
    credit: {
      species: 'Vicia faba',
      author: 'Krish Dulal',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Vicia_faba_flower_05.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f32',
    name: '紫薇花',
    planet: 'zhixue',
    fact: '紫薇花花瓣皱如皱纱，树皮光滑，俗称无皮树。',
    engraving: { motif: 'camellia', variant: 8 },
    photo: photoUrl('fx/f32.png'),
    credit: {
      species: 'Lagerstroemia indica',
      author: 'Chiring chandan',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Lagerstroemia_indica_flower_in_Barpeta_Assam.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f33',
    name: '款冬花',
    planet: 'zhike',
    fact: '款冬花冬末先花后叶，黄色头状花序。',
    engraving: { motif: 'daisy', variant: 1 },
    photo: photoUrl('fx/f33.png'),
    credit: {
      species: 'Tussilago farfara',
      author: 'David J',
      license: 'CC BY 2.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/2.0',
      url: 'https://commons.wikimedia.org/wiki/File:Tussilago_farfara_flowers6.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f34',
    name: '枇杷花',
    planet: 'zhike',
    fact: '枇杷花白色细碎，冬天开花，果实次年成熟。',
    engraving: { motif: 'spike', variant: 2 },
    photo: photoUrl('fx/f34.png'),
    credit: {
      species: 'Eriobotrya japonica',
      author: 'Mohamed Amarochan',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Eriobotrya_japonica_flower.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f35',
    name: '洋金花',
    planet: 'zhike',
    fact: '洋金花有毒，白色漏斗状花大如拳。',
    engraving: { motif: 'funnel', variant: 3 },
    photo: photoUrl('fx/f35.png'),
    credit: {
      species: 'Datura metel',
      author: 'Satdeep Gill',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Datura_metel_flower_near_Bahadurgarh,_Patiala_district,_India_03.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f36',
    name: '罂粟花',
    planet: 'zhike',
    fact: '罂粟花全株有毒，属于受管制的植物。',
    engraving: { motif: 'camellia', variant: 4 },
    photo: photoUrl('fx/f36.png'),
    credit: {
      species: 'Papaver somniferum',
      author: 'Donaviamoris',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Papaver_somniferum_flower_%D1%86%D0%B2%D0%B5%D1%82%D0%BE%D0%BA_%D0%BC%D0%B0%D0%BA%D0%B0.JPG',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f37',
    name: '鼠麴草',
    planet: 'zhike',
    fact: '鼠麴草黄色小头状花成簇，嫩叶可做青团。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f37.png'),
    credit: {
      species: 'Pseudognaphalium affine',
      author: 'Vinayaraj',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Gnaphalium_affine_-_Cotton_Weed_on_way_from_Gangria_to_Govindghat_at_Valley_of_Flowers_National_Park_-_during_LGFC_-_VOF_2019_(1).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f38',
    name: '白兰花',
    planet: 'zhike',
    fact: '白兰花白色长瓣，香气清远，江南常作佩花。',
    engraving: { motif: 'camellia', variant: 6 },
    photo: photoUrl('fx/f38.png'),
    credit: {
      species: 'Michelia alba',
      author: 'Forest and Kim Starr',
      license: 'CC BY 3.0 us',
      licenseUrl: 'https://creativecommons.org/licenses/by/3.0/us/deed.en',
      url: 'https://commons.wikimedia.org/wiki/File:Starr-090430-6893-Michelia_x_alba-flowers_and_leaves-Enchanting_Floral_Gardens_of_Kula-Maui_(24322925864).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f39',
    name: '柚子花',
    planet: 'zhike',
    fact: '柚子花白色簇生，有清香，果实就是柚子。',
    engraving: { motif: 'umbel', variant: 7 },
    photo: photoUrl('fx/f39.png'),
    credit: {
      species: 'Citrus maxima',
      author: 'Sayed lincoln',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Flower_of_citrus_maxima.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f40',
    name: '紫苏花',
    planet: 'zhike',
    fact: '紫苏花紫红色轮伞花序，叶片可作香料。',
    engraving: { motif: 'spike', variant: 8 },
    photo: photoUrl('fx/f40.png'),
    credit: {
      species: 'Perilla frutescens',
      author: 'Alex Abair',
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Perilla_frutescens_frutescens_732814331.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f41',
    name: '合欢花',
    planet: 'anshen',
    fact: '合欢花丝状雄蕊如绒球，叶片昼开夜合。',
    engraving: { motif: 'globular', variant: 1 },
    photo: photoUrl('fx/f41.png'),
    credit: {
      species: 'Albizia julibrissin',
      author: 'Chris Woodrich',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Albizia_julibrissin_(flower),_Leamington_Harbour,_Leamington,_Ontario,_2025-08-02.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f42',
    name: '百合花',
    planet: 'anshen',
    fact: '百合花六瓣反卷，有清香，鳞茎可食。',
    engraving: { motif: 'jasmine', variant: 2 },
    photo: photoUrl('fx/f42.png'),
    credit: {
      species: 'Lilium brownii',
      author: 'No machine-readable author provided. Denis Barthel assumed (based on copyright claims).',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'http://creativecommons.org/licenses/by-sa/3.0/',
      url: 'https://commons.wikimedia.org/wiki/File:Lilium_brownii_flora_frontal.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f43',
    name: '薰衣草',
    planet: 'anshen',
    fact: '薰衣草紫色花穗随风摇曳，香气持久。',
    engraving: { motif: 'spike', variant: 3 },
    photo: photoUrl('fx/f43.png'),
    credit: {
      species: 'Lavandula angustifolia',
      author: 'Norbert Nagel',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Lavandula_angustifolia_-_lavender_-_Lavendel_-_01.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f44',
    name: '洋甘菊',
    planet: 'anshen',
    fact: '洋甘菊白色舌状花黄色花心，常用来泡茶。',
    engraving: { motif: 'daisy', variant: 4 },
    photo: photoUrl('fx/f44.png'),
    credit: {
      species: 'Matricaria chamomilla',
      author: 'Rasbak',
      license: 'CC BY-SA 3.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
      url: 'https://commons.wikimedia.org/wiki/File:Matricaria_chamomilla_flower_(02).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f45',
    name: '啤酒花',
    planet: 'anshen',
    fact: '啤酒花是啤酒的苦味来源，雌花序像球果。',
    engraving: { motif: 'spike', variant: 5 },
    photo: photoUrl('fx/f45.png'),
    credit: {
      species: 'Humulus lupulus',
      author: 'JackyM59',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:C%C3%B4nes_d%27Inflorescences_femelles_de_houblon_(Humulus_lupulus).jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f46',
    name: '香蜂草',
    planet: 'anshen',
    fact: '香蜂草白色唇形小花，有柠檬香气。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f46.png'),
    credit: {
      species: 'Melissa officinalis',
      author: 'Alex Abair',
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Melissa_officinalis_683682640.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f47',
    name: '迷迭香',
    planet: 'anshen',
    fact: '迷迭香针叶香气浓烈，名字意为“海洋之露”。',
    engraving: { motif: 'spike', variant: 7 },
    photo: photoUrl('fx/f47.png'),
    credit: {
      species: 'Salvia rosmarinus',
      author: 'JArribasphoto',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Dos_flores_violetas_de_romero_(Salvia_rosmarinus)_entre_hojas.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
  {
    id: 'f48',
    name: '缬草',
    planet: 'anshen',
    fact: '缬草淡粉色伞房花序，根有特殊气味。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f48.png'),
    credit: {
      species: 'Valeriana officinalis',
      author: 'Ivar Leidus',
      license: 'CC BY-SA 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
      url: 'https://commons.wikimedia.org/wiki/File:Valeriana_officinalis_inflorescence_-_Niitv%C3%A4lja.jpg',
      note: '图片经裁切并做雕版线网风格化处理'
    }
  },
]

const BY_NAME = new Map(FLOWER_LIBRARY.map(entry => [entry.name, entry]))
const BY_ID = new Map(FLOWER_LIBRARY.map(entry => [entry.id, entry]))

export function flowerEntry(nameOrId) {
  const key = String(nameOrId || '').trim()
  return BY_NAME.get(key) || BY_ID.get(key) || null
}

// 印章照片：内容库里有图就返回图片地址，否则返回空串，交给调用方走线刻
export function stampPhoto(nameOrId) {
  return flowerEntry(nameOrId)?.photo || ''
}

export function stampCredit(nameOrId) {
  return flowerEntry(nameOrId)?.credit || null
}
