// 花信与专注花印章：21 枚二十四番花信 + 45 枚花类中药，由花时记美术包接入。
// 已删除 6 枚有毒/成瘾花（hx03、hx04、hx24、f20、f35、f36），备份见 docs/花邮票接入/backup/。
// 图片是本地打包的雕版线网风格化照片；花图不保留出处与署名（demo 阶段，
// 正式素材中标后整体替换）。
//
// 字段：
//   id         与美术包图片同名（hx01..hx24、f01..f48）
//   name       印章名称
//   planet     所属星球 id（huaxin / qingre / liqi / huoxue / zhixue / zhike / anshen）
//   fact       一句公开常识，≤40 字；不写疗效、不虚构出处
//   engraving  { motif, variant }：无照片时的线刻图案
//   photo      相对 src/assets/flowers 的图片路径
//   species    拉丁学名（邮票副题用）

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
    species: 'Prunus mume'
  },
  {
    id: 'hx02',
    name: '山茶花',
    planet: 'huaxin',
    fact: '小寒二候的花信是山茶花，花瓣层层叠叠，冬春开放。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('hx/hx02.png'),
    species: 'Camellia japonica'
  },
  {
    id: 'hx05',
    name: '春兰',
    planet: 'huaxin',
    fact: '大寒二候的花信是兰花，图中为春兰，一茎一花。',
    engraving: { motif: 'leaf', variant: 5 },
    photo: photoUrl('hx/hx05.png'),
    species: 'Cymbidium goeringii'
  },
  {
    id: 'hx06',
    name: '山矾',
    planet: 'huaxin',
    fact: '大寒三候的花信是山矾，白色小花簇生于枝头。',
    engraving: { motif: 'umbel', variant: 6 },
    photo: photoUrl('hx/hx06.png'),
    species: 'Symplocos sumuntia'
  },
  {
    id: 'hx07',
    name: '迎春花',
    planet: 'huaxin',
    fact: '立春一候的花信是迎春花，先花后叶，早春开黄花。',
    engraving: { motif: 'jasmine', variant: 7 },
    photo: photoUrl('hx/hx07.png'),
    species: 'Jasminum nudiflorum'
  },
  {
    id: 'hx08',
    name: '樱桃',
    planet: 'huaxin',
    fact: '立春二候的花信是樱桃，白花五瓣，花后结樱桃。',
    engraving: { motif: 'plum', variant: 8 },
    photo: photoUrl('hx/hx08.png'),
    species: 'Prunus avium'
  },
  {
    id: 'hx09',
    name: '玉兰',
    planet: 'huaxin',
    fact: '立春三候的花信是望春，图中为玉兰，花朵直立如杯。',
    engraving: { motif: 'camellia', variant: 9 },
    photo: photoUrl('hx/hx09.png'),
    species: 'Magnolia denudata'
  },
  {
    id: 'hx10',
    name: '油菜花',
    planet: 'huaxin',
    fact: '雨水一候的花信是菜花，图中为油菜花，四瓣黄花开成片。',
    engraving: { motif: 'umbel', variant: 10 },
    photo: photoUrl('hx/hx10.png'),
    species: 'Brassica napus'
  },
  {
    id: 'hx11',
    name: '杏花',
    planet: 'huaxin',
    fact: '雨水二候的花信是杏花，粉白五瓣，先叶开放。',
    engraving: { motif: 'plum', variant: 11 },
    photo: photoUrl('hx/hx11.png'),
    species: 'Prunus armeniaca'
  },
  {
    id: 'hx12',
    name: '李花',
    planet: 'huaxin',
    fact: '雨水三候的花信是李花，图中为欧洲李，白花成簇。',
    engraving: { motif: 'plum', variant: 12 },
    photo: photoUrl('hx/hx12.png'),
    species: 'Prunus domestica'
  },
  {
    id: 'hx13',
    name: '桃花',
    planet: 'huaxin',
    fact: '惊蛰一候的花信是桃花，粉色五瓣，先叶开放。',
    engraving: { motif: 'plum', variant: 13 },
    photo: photoUrl('hx/hx13.png'),
    species: 'Prunus persica'
  },
  {
    id: 'hx14',
    name: '棣棠',
    planet: 'huaxin',
    fact: '惊蛰二候的花信是棠梨，图中为棣棠，黄花单生于枝端。',
    engraving: { motif: 'daisy', variant: 14 },
    photo: photoUrl('hx/hx14.png'),
    species: 'Kerria japonica'
  },
  {
    id: 'hx15',
    name: '蔷薇',
    planet: 'huaxin',
    fact: '惊蛰三候的花信是蔷薇，小花成簇，枝上有皮刺。',
    engraving: { motif: 'umbel', variant: 15 },
    photo: photoUrl('hx/hx15.png'),
    species: 'Rosa multiflora'
  },
  {
    id: 'hx16',
    name: '海棠',
    planet: 'huaxin',
    fact: '春分一候的花信是海棠，图中为湖北海棠，花粉白成簇。',
    engraving: { motif: 'plum', variant: 16 },
    photo: photoUrl('hx/hx16.png'),
    species: 'Malus hupehensis'
  },
  {
    id: 'hx17',
    name: '梨花',
    planet: 'huaxin',
    fact: '春分二候的花信是梨花，图中为沙梨，白花五瓣。',
    engraving: { motif: 'plum', variant: 17 },
    photo: photoUrl('hx/hx17.png'),
    species: 'Pyrus pyrifolia'
  },
  {
    id: 'hx18',
    name: '紫玉兰',
    planet: 'huaxin',
    fact: '春分三候的花信是木兰，图中为紫玉兰，花被片紫色。',
    engraving: { motif: 'camellia', variant: 18 },
    photo: photoUrl('hx/hx18.png'),
    species: 'Magnolia liliiflora'
  },
  {
    id: 'hx19',
    name: '泡桐',
    planet: 'huaxin',
    fact: '清明一候的花信是桐花，图中为泡桐，紫花呈钟状。',
    engraving: { motif: 'funnel', variant: 19 },
    photo: photoUrl('hx/hx19.png'),
    species: 'Paulownia tomentosa'
  },
  {
    id: 'hx20',
    name: '麦花',
    planet: 'huaxin',
    fact: '清明二候的花信是麦花，小麦的花很小，靠风传粉。',
    engraving: { motif: 'spike', variant: 20 },
    photo: photoUrl('hx/hx20.png'),
    species: 'Triticum aestivum'
  },
  {
    id: 'hx21',
    name: '柳花',
    planet: 'huaxin',
    fact: '清明三候的花信是柳花，垂柳的花序细长下垂。',
    engraving: { motif: 'spike', variant: 21 },
    photo: photoUrl('hx/hx21.png'),
    species: 'Salix babylonica'
  },
  {
    id: 'hx22',
    name: '芍药',
    planet: 'huaxin',
    fact: '谷雨一候的花信是牡丹，图中为芍药，花朵大而艳。',
    engraving: { motif: 'camellia', variant: 22 },
    photo: photoUrl('hx/hx22.png'),
    species: 'Paeonia lactiflora'
  },
  {
    id: 'hx23',
    name: '蔷薇莓',
    planet: 'huaxin',
    fact: '谷雨二候的花信是荼蘼，图中为蔷薇莓，白花五瓣。',
    engraving: { motif: 'plum', variant: 23 },
    photo: photoUrl('hx/hx23.png'),
    species: 'Rubus rosifolius'
  },
  {
    id: 'f01',
    name: '金银花',
    planet: 'qingre',
    fact: '金银花一蒂双花，初开白色，后变黄色。',
    engraving: { motif: 'umbel', variant: 1 },
    photo: photoUrl('fx/f01.png'),
    species: 'Lonicera japonica'
  },
  {
    id: 'f02',
    name: '栀子花',
    planet: 'qingre',
    fact: '栀子花白色六瓣，果实可作天然黄色染料。',
    engraving: { motif: 'jasmine', variant: 2 },
    photo: photoUrl('fx/f02.png'),
    species: 'Gardenia jasminoides'
  },
  {
    id: 'f03',
    name: '野菊花',
    planet: 'qingre',
    fact: '野菊花是菊科的小黄菊，秋天开在田野路边。',
    engraving: { motif: 'daisy', variant: 3 },
    photo: photoUrl('fx/f03.png'),
    species: 'Chrysanthemum indicum'
  },
  {
    id: 'f04',
    name: '密蒙花',
    planet: 'qingre',
    fact: '密蒙花的花穗细碎如米，也被用来染黄色。',
    engraving: { motif: 'spike', variant: 4 },
    photo: photoUrl('fx/f04.png'),
    species: 'Buddleja officinalis'
  },
  {
    id: 'f05',
    name: '葛花',
    planet: 'qingre',
    fact: '葛花是豆科葛藤的花，紫蝶形花成串开放。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f05.png'),
    species: 'Pueraria montana'
  },
  {
    id: 'f06',
    name: '鱼腥草',
    planet: 'qingre',
    fact: '鱼腥草四片白色苞片托着一穗黄花，有鱼腥味。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f06.png'),
    species: 'Houttuynia cordata'
  },
  {
    id: 'f07',
    name: '蒲公英花',
    planet: 'qingre',
    fact: '蒲公英花是黄色头状花序，种子带冠毛随风飘散。',
    engraving: { motif: 'daisy', variant: 7 },
    photo: photoUrl('fx/f07.png'),
    species: 'Taraxacum mongolicum'
  },
  {
    id: 'f08',
    name: '垂盆草',
    planet: 'qingre',
    fact: '垂盆草开五瓣小黄花，常长在石缝和墙头。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f08.png'),
    species: 'Sedum sarmentosum'
  },
  {
    id: 'f09',
    name: '玫瑰花',
    planet: 'liqi',
    fact: '玫瑰花紫红重瓣，枝上有密刺，香气浓烈。',
    engraving: { motif: 'camellia', variant: 1 },
    photo: photoUrl('fx/f09.png'),
    species: 'Rosa rugosa'
  },
  {
    id: 'f10',
    name: '厚朴花',
    planet: 'liqi',
    fact: '厚朴花白色花瓣厚实，花蕾与树皮都可入药。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('fx/f10.png'),
    species: 'Magnolia officinalis'
  },
  {
    id: 'f11',
    name: '佛手花',
    planet: 'liqi',
    fact: '佛手花白色五瓣，果实形似手指，故名佛手。',
    engraving: { motif: 'plum', variant: 3 },
    photo: photoUrl('fx/f11.png'),
    species: 'Citrus medica'
  },
  {
    id: 'f12',
    name: '绿萼梅',
    planet: 'liqi',
    fact: '绿萼梅是梅花的变种，花萼绿色，花白清香。',
    engraving: { motif: 'plum', variant: 4 },
    photo: photoUrl('fx/f12.png'),
    species: 'Prunus mume'
  },
  {
    id: 'f13',
    name: '丁香',
    planet: 'liqi',
    fact: '丁香既是木犀科的观赏花，也指桃金娘科的香料。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f13.png'),
    species: 'Syringa（丁香属）'
  },
  {
    id: 'f14',
    name: '旋覆花',
    planet: 'liqi',
    fact: '旋覆花黄色舌状花，外圈花瓣旋着展开。',
    engraving: { motif: 'daisy', variant: 6 },
    photo: photoUrl('fx/f14.png'),
    species: 'Inula japonica'
  },
  {
    id: 'f15',
    name: '茉莉花',
    planet: 'liqi',
    fact: '茉莉花白色重瓣，夏夜香气最浓，可窨茶。',
    engraving: { motif: 'jasmine', variant: 7 },
    photo: photoUrl('fx/f15.png'),
    species: 'Jasminum sambac'
  },
  {
    id: 'f16',
    name: '素馨花',
    planet: 'liqi',
    fact: '素馨花白色六瓣，枝条柔蔓，是常见的香花。',
    engraving: { motif: 'jasmine', variant: 8 },
    photo: photoUrl('fx/f16.png'),
    species: 'Jasminum grandiflorum'
  },
  {
    id: 'f17',
    name: '红花',
    planet: 'huoxue',
    fact: '红花是橘红色管状花，晒干后可作染料。',
    engraving: { motif: 'umbel', variant: 1 },
    photo: photoUrl('fx/f17.png'),
    species: 'Carthamus tinctorius'
  },
  {
    id: 'f18',
    name: '月季花',
    planet: 'huoxue',
    fact: '月季花月月都能开，红色花瓣层层叠叠。',
    engraving: { motif: 'camellia', variant: 2 },
    photo: photoUrl('fx/f18.png'),
    species: 'Rosa chinensis'
  },
  {
    id: 'f19',
    name: '凌霄花',
    planet: 'huoxue',
    fact: '凌霄花橙红色漏斗状，攀援高枝而开。',
    engraving: { motif: 'funnel', variant: 3 },
    photo: photoUrl('fx/f19.png'),
    species: 'Campsis grandiflora'
  },
  {
    id: 'f21',
    name: '益母草',
    planet: 'huoxue',
    fact: '益母草开紫红色轮伞花序，茎四棱形。',
    engraving: { motif: 'spike', variant: 5 },
    photo: photoUrl('fx/f21.png'),
    species: 'Leonurus japonicus'
  },
  {
    id: 'f22',
    name: '泽兰',
    planet: 'huoxue',
    fact: '泽兰开白色小穗，茎方形有棱，叶对生。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f22.png'),
    species: 'Lycopus lucidus'
  },
  {
    id: 'f23',
    name: '伸筋草',
    planet: 'huoxue',
    fact: '伸筋草是石松类植物，孢子叶穗直立如松针。',
    engraving: { motif: 'spike', variant: 7 },
    photo: photoUrl('fx/f23.png'),
    species: 'Lycopodium japonicum'
  },
  {
    id: 'f24',
    name: '紫荆花',
    planet: 'huoxue',
    fact: '紫荆花紫红色蝶形花，簇生在老枝上。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f24.png'),
    species: 'Cercis chinensis'
  },
  {
    id: 'f25',
    name: '槐花',
    planet: 'zhixue',
    fact: '槐花黄白色蝶形花成穗，夏季开满树冠。',
    engraving: { motif: 'spike', variant: 1 },
    photo: photoUrl('fx/f25.png'),
    species: 'Styphnolobium japonicum'
  },
  {
    id: 'f26',
    name: '鸡冠花',
    planet: 'zhixue',
    fact: '鸡冠花的花序扁平如鸡冠，颜色鲜艳。',
    engraving: { motif: 'spike', variant: 2 },
    photo: photoUrl('fx/f26.png'),
    species: 'Celosia cristata'
  },
  {
    id: 'f27',
    name: '荠菜花',
    planet: 'zhixue',
    fact: '荠菜花白色小花成总状花序，角果像小爱心。',
    engraving: { motif: 'spike', variant: 3 },
    photo: photoUrl('fx/f27.png'),
    species: 'Capsella bursa-pastoris'
  },
  {
    id: 'f28',
    name: '白茅花',
    planet: 'zhixue',
    fact: '白茅花白色穗状花序，柔毛如絮。',
    engraving: { motif: 'spike', variant: 4 },
    photo: photoUrl('fx/f28.png'),
    species: 'Imperata cylindrica'
  },
  {
    id: 'f29',
    name: '木槿花',
    planet: 'zhixue',
    fact: '木槿花朝开暮落，所以又叫朝开暮落花。',
    engraving: { motif: 'camellia', variant: 5 },
    photo: photoUrl('fx/f29.png'),
    species: 'Hibiscus syriacus'
  },
  {
    id: 'f30',
    name: '荷花',
    planet: 'zhixue',
    fact: '荷花花大色艳，地下茎就是莲藕。',
    engraving: { motif: 'camellia', variant: 6 },
    photo: photoUrl('fx/f30.png'),
    species: 'Nelumbo nucifera'
  },
  {
    id: 'f31',
    name: '蚕豆花',
    planet: 'zhixue',
    fact: '蚕豆花白色带紫斑，豆荚肥厚。',
    engraving: { motif: 'umbel', variant: 7 },
    photo: photoUrl('fx/f31.png'),
    species: 'Vicia faba'
  },
  {
    id: 'f32',
    name: '紫薇花',
    planet: 'zhixue',
    fact: '紫薇花花瓣皱如皱纱，树皮光滑，俗称无皮树。',
    engraving: { motif: 'camellia', variant: 8 },
    photo: photoUrl('fx/f32.png'),
    species: 'Lagerstroemia indica'
  },
  {
    id: 'f33',
    name: '款冬花',
    planet: 'zhike',
    fact: '款冬花冬末先花后叶，黄色头状花序。',
    engraving: { motif: 'daisy', variant: 1 },
    photo: photoUrl('fx/f33.png'),
    species: 'Tussilago farfara'
  },
  {
    id: 'f34',
    name: '枇杷花',
    planet: 'zhike',
    fact: '枇杷花白色细碎，冬天开花，果实次年成熟。',
    engraving: { motif: 'spike', variant: 2 },
    photo: photoUrl('fx/f34.png'),
    species: 'Eriobotrya japonica'
  },
  {
    id: 'f37',
    name: '鼠麴草',
    planet: 'zhike',
    fact: '鼠麴草黄色小头状花成簇，嫩叶可做青团。',
    engraving: { motif: 'umbel', variant: 5 },
    photo: photoUrl('fx/f37.png'),
    species: 'Pseudognaphalium affine'
  },
  {
    id: 'f38',
    name: '白兰花',
    planet: 'zhike',
    fact: '白兰花白色长瓣，香气清远，江南常作佩花。',
    engraving: { motif: 'camellia', variant: 6 },
    photo: photoUrl('fx/f38.png'),
    species: 'Michelia alba'
  },
  {
    id: 'f39',
    name: '柚子花',
    planet: 'zhike',
    fact: '柚子花白色簇生，有清香，果实就是柚子。',
    engraving: { motif: 'umbel', variant: 7 },
    photo: photoUrl('fx/f39.png'),
    species: 'Citrus maxima'
  },
  {
    id: 'f40',
    name: '紫苏花',
    planet: 'zhike',
    fact: '紫苏花紫红色轮伞花序，叶片可作香料。',
    engraving: { motif: 'spike', variant: 8 },
    photo: photoUrl('fx/f40.png'),
    species: 'Perilla frutescens'
  },
  {
    id: 'f41',
    name: '合欢花',
    planet: 'anshen',
    fact: '合欢花丝状雄蕊如绒球，叶片昼开夜合。',
    engraving: { motif: 'globular', variant: 1 },
    photo: photoUrl('fx/f41.png'),
    species: 'Albizia julibrissin'
  },
  {
    id: 'f42',
    name: '百合花',
    planet: 'anshen',
    fact: '百合花六瓣反卷，有清香，鳞茎可食。',
    engraving: { motif: 'jasmine', variant: 2 },
    photo: photoUrl('fx/f42.png'),
    species: 'Lilium brownii'
  },
  {
    id: 'f43',
    name: '薰衣草',
    planet: 'anshen',
    fact: '薰衣草紫色花穗随风摇曳，香气持久。',
    engraving: { motif: 'spike', variant: 3 },
    photo: photoUrl('fx/f43.png'),
    species: 'Lavandula angustifolia'
  },
  {
    id: 'f44',
    name: '洋甘菊',
    planet: 'anshen',
    fact: '洋甘菊白色舌状花黄色花心，常用来泡茶。',
    engraving: { motif: 'daisy', variant: 4 },
    photo: photoUrl('fx/f44.png'),
    species: 'Matricaria chamomilla'
  },
  {
    id: 'f45',
    name: '啤酒花',
    planet: 'anshen',
    fact: '啤酒花是啤酒的苦味来源，雌花序像球果。',
    engraving: { motif: 'spike', variant: 5 },
    photo: photoUrl('fx/f45.png'),
    species: 'Humulus lupulus'
  },
  {
    id: 'f46',
    name: '香蜂草',
    planet: 'anshen',
    fact: '香蜂草白色唇形小花，有柠檬香气。',
    engraving: { motif: 'spike', variant: 6 },
    photo: photoUrl('fx/f46.png'),
    species: 'Melissa officinalis'
  },
  {
    id: 'f47',
    name: '迷迭香',
    planet: 'anshen',
    fact: '迷迭香针叶香气浓烈，名字意为“海洋之露”。',
    engraving: { motif: 'spike', variant: 7 },
    photo: photoUrl('fx/f47.png'),
    species: 'Salvia rosmarinus'
  },
  {
    id: 'f48',
    name: '缬草',
    planet: 'anshen',
    fact: '缬草淡粉色伞房花序，根有特殊气味。',
    engraving: { motif: 'umbel', variant: 8 },
    photo: photoUrl('fx/f48.png'),
    species: 'Valeriana officinalis'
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

// 花图不保留出处与署名：始终返回 null，调用方的「图片来源」面板带 v-if，会自然不渲染。
export function stampCredit() {
  return null
}
