// 36 枚印章的「图片来源」署名数据，供 StampDetail.vue 的图片来源面板使用。
//
// 数据逐条录自 docs/stamp-art-pack/reports/ 下的实际报告（2026-12-14 核对），不得凭记忆改写：
//   1) 18 枚写实照片印章：reports/写实照片印章-来源与许可.json（同名 .md）。
//      作者、许可、许可链接、来源页、裁切框、修改说明、源文件 SHA-256 均以该报告为准；
//      其中 10 枚为 CC BY-SA（shareAlike: true），衍生印章对外发布须相同方式共享。
//   2) 其余 18 枚：reports/generation-records.json（2026-12-13 原始管线记录）。
//      注意该文件里 18 枚已被写实照片替换（替换前的 drawn/ai 记录已失效），
//      本模块只对未替换的 18 枚取数：2 枚 NASA 公有领域照片（日食、月相）、
//      12 枚 AI 生成（Pollinations image API，turbo/sana）、
//      4 枚程序化绘制（PIL：蒲公英、流星、斗拱、屋脊兽）。
//
// 当前 36 枚口径：18 写实照片 + 2 NASA 照片 + 12 AI 生成 + 4 程序化绘制。
// 18 枚照片许可分布：CC BY-SA 10、CC BY 4.0 3、CC BY 2.0 1、CC0 2、Public domain 2。
//
// 花时记内容库（flower-library.js 的 stampCredit）继续可用：
// stampCreditFor 只命中 36 枚印章 id；花信 / 中药花等条目返回 null，
// 由 StampDetail.vue 回退到 stampCredit，两边不冲突。

import { stampEntry } from './stamp-library.js'

export const STAMP_CREDITS = {
  // 蝉蜕 · 写实照片印章 · CC BY-SA 相同方式共享
  "animal-cicada-shell": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Cicada exuvia.jpg",
    author: "Basile Morin",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3ACicada_exuvia.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d2/Cicada_exuvia.jpg/1280px-Cicada_exuvia.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    shareAlike: true,
  },
  // 蜜蜂 · AI 生成
  "animal-bee": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "sana",
    generator: "Pollinations image API · model sana",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 企鹅 · AI 生成
  "animal-penguin": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 大雁 · AI 生成
  "animal-goose": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 蜘蛛 · AI 生成
  "animal-spider": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 鲸 · 写实照片印章 · CC BY-SA 相同方式共享
  "animal-whale": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Humpback whale (Megaptera novaeangliae) calf Moorea 2.jpg",
    author: "Charles J. Sharp",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3AHumpback_whale_%28Megaptera_novaeangliae%29_calf_Moorea_2.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/03/Humpback_whale_%28Megaptera_novaeangliae%29_calf_Moorea_2.jpg/1280px-Humpback_whale_%28Megaptera_novaeangliae%29_calf_Moorea_2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "主体掩膜 lowchroma（阈值 40）",
    shareAlike: true,
  },
  // 银杏叶 · AI 生成
  "plant-ginkgo": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 蒲公英 · 程序化绘制
  "plant-dandelion": {
    kind: "drawn",
    sourceType: "程序化绘制",
    generator: "程序化绘制（PIL）",
    description: "PIL 绘制蒲公英冠毛球：28 组放射细毛、中心花托、三颗飘散种子与茎，纯黑底。",
    shareAlike: false,
  },
  // 荷叶 · AI 生成
  "plant-lotus-leaf": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 年轮 · 写实照片印章 · CC BY-SA 相同方式共享
  "plant-tree-rings": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Beech growth rings.jpg",
    author: "SKas",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3ABeech_growth_rings.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c7/Beech_growth_rings.jpg/1280px-Beech_growth_rings.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    shareAlike: true,
  },
  // 松果 · 写实照片印章 · CC BY-SA 相同方式共享
  "plant-pinecone": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Pinus coulteri MHNT Cone.jpg",
    author: "Didier Descouens",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3APinus_coulteri_MHNT_Cone.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/1d/Pinus_coulteri_MHNT_Cone.jpg/1280px-Pinus_coulteri_MHNT_Cone.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "裁切框越界部分按边缘像素延展填充；主体掩膜 chroma（阈值 18）",
    shareAlike: true,
  },
  // 竹子 · AI 生成
  "plant-bamboo": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 北斗七星 · 写实照片印章
  "space-big-dipper": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "Ursa Major",
    author: "E. Slawik/NOIRLab/NSF/AURA/M. Zamani",
    license: "CC BY 4.0",
    licenseUrl: "https://noirlab.edu/public/copyright/",
    url: "https://noirlab.edu/public/images/ursa-major/",
    directUrl: "https://storage.noirlab.edu/media/archives/images/large/ursa-major.jpg",
    modifications: "只保留北斗七星 7 颗星（按星图角距匹配定位）",
    shareAlike: false,
  },
  // 日食 · NASA 公有领域照片
  "space-solar-eclipse": {
    kind: "nasa",
    sourceType: "NASA 公有领域照片",
    title: "2017 Total Solar Eclipse",
    author: "NASA / Aubrey Gemignani",
    license: "Public Domain (NASA media usage guidelines)",
    licenseUrl: "https://www.nasa.gov/nasa-brand-center/images-and-media/",
    url: "https://images.nasa.gov/details/NHQ201708210100",
    directUrl: "https://images-assets.nasa.gov/image/NHQ201708210100/NHQ201708210100~medium.jpg",
    modifications: "中心方裁日冕、压黑天空并映射为纸色，再经四级色阶与 45°/6px 斜线网屏；颜色改为太空主题单色 ramp。",
    shareAlike: false,
  },
  // 月相 · NASA 公有领域照片
  "space-moon-phase": {
    kind: "nasa",
    sourceType: "NASA 公有领域照片",
    title: "Moon Phase and Libration 2028 · Waxing Crescent",
    author: "NASA's Scientific Visualization Studio / Ernie Wright",
    license: "Public Domain (NASA media usage guidelines)",
    licenseUrl: "https://www.nasa.gov/nasa-brand-center/images-and-media/",
    url: "https://svs.gsfc.nasa.gov/5187/",
    directUrl: "https://svs.gsfc.nasa.gov/vis/a000000/a005000/a005048/phase_waxing_crescent.2028_print.jpg",
    modifications: "提取完整月盘、抬升地照亮度（×1.25 后 γ=0.55）、缩放至画布 75% 并置于纯黑底，再经四级色阶与 45°/6px 斜线网屏；仅保留明暗结构，颜色改为太空主题单色 ramp。",
    shareAlike: false,
  },
  // 流星 · 程序化绘制
  "space-meteor": {
    kind: "drawn",
    sourceType: "程序化绘制",
    generator: "程序化绘制（PIL）",
    description: "PIL 绘制流星：锥形亮迹、圆形亮头、3 颗溅射点与 6 颗暗星，纯黑底。",
    shareAlike: false,
  },
  // 土星 · 写实照片印章
  "space-saturn": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "Latest Saturn Portrait",
    author: "NASA, ESA, A. Simon (Goddard Space Flight Center), and M.H. Wong (University of California, Berkeley)",
    license: "CC BY 4.0",
    licenseUrl: "https://esahubble.org/copyright/",
    url: "https://esahubble.org/images/heic1917a/",
    directUrl: "https://cdn.esahubble.org/archives/images/large/heic1917a.jpg",
    modifications: "裁切框越界部分按边缘像素延展填充",
    shareAlike: false,
  },
  // 银河 · 写实照片印章
  "space-milky-way": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "The Outstretched Milky Way",
    author: "CTIO/NOIRLab/NSF/AURA/B. Tafreshi",
    license: "CC BY 4.0",
    licenseUrl: "https://noirlab.edu/public/copyright/",
    url: "https://noirlab.edu/public/images/iotw2214a/",
    directUrl: "https://storage.noirlab.edu/media/archives/images/large/iotw2214a.jpg",
    shareAlike: false,
  },
  // 榫卯 · 写实照片印章
  "build-mortise-tenon": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:桃園警察局日式宿舍繼手.jpg",
    author: "氏子",
    license: "CC0",
    licenseUrl: "http://creativecommons.org/publicdomain/zero/1.0/deed.en",
    url: "https://commons.wikimedia.org/wiki/File%3A%E6%A1%83%E5%9C%92%E8%AD%A6%E5%AF%9F%E5%B1%80%E6%97%A5%E5%BC%8F%E5%AE%BF%E8%88%8D%E7%B9%BC%E6%89%8B.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/03/%E6%A1%83%E5%9C%92%E8%AD%A6%E5%AF%9F%E5%B1%80%E6%97%A5%E5%BC%8F%E5%AE%BF%E8%88%8D%E7%B9%BC%E6%89%8B.jpg/1280px-%E6%A1%83%E5%9C%92%E8%AD%A6%E5%AF%9F%E5%B1%80%E6%97%A5%E5%BC%8F%E5%AE%BF%E8%88%8D%E7%B9%BC%E6%89%8B.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "gamma 1.2",
    shareAlike: false,
  },
  // 斗拱 · 程序化绘制
  "build-dougong": {
    kind: "drawn",
    sourceType: "程序化绘制",
    generator: "程序化绘制（PIL）",
    description: "PIL 绘制斗拱：檐枋、中心柱叠、三层横臂与斗块、斜撑，纯黑底。",
    shareAlike: false,
  },
  // 日晷 · 写实照片印章 · CC BY-SA 相同方式共享
  "build-sundial": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Sundial on the porch of St. Giles Church, Chesterton.jpg",
    author: "DeFacto",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3ASundial_on_the_porch_of_St._Giles_Church%2C_Chesterton.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/58/Sundial_on_the_porch_of_St._Giles_Church%2C_Chesterton.jpg/1280px-Sundial_on_the_porch_of_St._Giles_Church%2C_Chesterton.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    shareAlike: true,
  },
  // 赵州桥 · 写实照片印章
  "build-zhaozhou-bridge": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Anji (Zhaozhou) Bridge 2011.jpg",
    author: "crazlei",
    license: "CC BY 2.0",
    licenseUrl: "https://creativecommons.org/licenses/by/2.0",
    url: "https://commons.wikimedia.org/wiki/File%3AAnji_%28Zhaozhou%29_Bridge_2011.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/14/Anji_%28Zhaozhou%29_Bridge_2011.jpg/1280px-Anji_%28Zhaozhou%29_Bridge_2011.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    shareAlike: false,
  },
  // 屋脊兽 · 程序化绘制
  "build-ridge-beast": {
    kind: "drawn",
    sourceType: "程序化绘制",
    generator: "程序化绘制（PIL）",
    description: "PIL 绘制屋脊兽侧影：蹲坐神兽、鬃毛、卷尾与脊瓦底座，眼与口以纸色镂空，纯黑底。",
    shareAlike: false,
  },
  // 马头墙 · 写实照片印章 · CC BY-SA 相同方式共享
  "build-horse-head-wall": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:中共浙东区委成立旧址的马头墙.jpg",
    author: "Mir7ror",
    license: "CC BY-SA 3.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/3.0",
    url: "https://commons.wikimedia.org/wiki/File%3A%E4%B8%AD%E5%85%B1%E6%B5%99%E4%B8%9C%E5%8C%BA%E5%A7%94%E6%88%90%E7%AB%8B%E6%97%A7%E5%9D%80%E7%9A%84%E9%A9%AC%E5%A4%B4%E5%A2%99.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2c/%E4%B8%AD%E5%85%B1%E6%B5%99%E4%B8%9C%E5%8C%BA%E5%A7%94%E6%88%90%E7%AB%8B%E6%97%A7%E5%9D%80%E7%9A%84%E9%A9%AC%E5%A4%B4%E5%A2%99.jpg/1280px-%E4%B8%AD%E5%85%B1%E6%B5%99%E4%B8%9C%E5%8C%BA%E5%A7%94%E6%88%90%E7%AB%8B%E6%97%A7%E5%9D%80%E7%9A%84%E9%A9%AC%E5%A4%B4%E5%A2%99.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "主体掩膜 lowchroma（阈值 35）",
    shareAlike: true,
  },
  // 彩虹 · 写实照片印章 · CC BY-SA 相同方式共享
  "nature-rainbow": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Rainbow sky clouds.jpg",
    author: "Microrao",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3ARainbow_sky_clouds.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/36/Rainbow_sky_clouds.jpg/1280px-Rainbow_sky_clouds.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "主体掩膜 satlocal（阈值 0.03）",
    shareAlike: true,
  },
  // 钟乳石 · 写实照片印章 · CC BY-SA 相同方式共享
  "nature-stalactite": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:2015 Jaskinia Niedźwiedzia w Kletnie, szata naciekowa 26.jpg",
    author: "Jacek Halicki",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3A2015_Jaskinia_Nied%C5%BAwiedzia_w_Kletnie%2C_szata_naciekowa_26.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d8/2015_Jaskinia_Nied%C5%BAwiedzia_w_Kletnie%2C_szata_naciekowa_26.jpg/1280px-2015_Jaskinia_Nied%C5%BAwiedzia_w_Kletnie%2C_szata_naciekowa_26.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    shareAlike: true,
  },
  // 火山 · 写实照片印章 · CC BY-SA 相同方式共享
  "nature-volcano": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:001 Volcano eruption of Litli-Hrútur in Iceland in 2023 Photo by Giles Laurent.jpg",
    author: "Giles Laurent",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3A001_Volcano_eruption_of_Litli-Hr%C3%BAtur_in_Iceland_in_2023_Photo_by_Giles_Laurent.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/04/001_Volcano_eruption_of_Litli-Hr%C3%BAtur_in_Iceland_in_2023_Photo_by_Giles_Laurent.jpg/1280px-001_Volcano_eruption_of_Litli-Hr%C3%BAtur_in_Iceland_in_2023_Photo_by_Giles_Laurent.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "浅色低彩背景落纸色（亮度>0.45、色度<45）；暗部与高色度取大者上墨（熔岩不被高亮度冲淡）",
    shareAlike: true,
  },
  // 潮汐 · AI 生成
  "nature-tide": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 雪花 · AI 生成
  "nature-snowflake": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 琥珀 · AI 生成
  "nature-amber": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 邮票 · 写实照片印章
  "life-postage-stamp": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Turkish postage stamp, Selimiye Mosque, Scott No. J61, issued 1913.jpg",
    author: "Unknown author",
    license: "Public domain",
    licenseUrl: "",
    url: "https://commons.wikimedia.org/wiki/File%3ATurkish_postage_stamp%2C_Selimiye_Mosque%2C_Scott_No._J61%2C_issued_1913.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2f/Turkish_postage_stamp%2C_Selimiye_Mosque%2C_Scott_No._J61%2C_issued_1913.jpg/1280px-Turkish_postage_stamp%2C_Selimiye_Mosque%2C_Scott_No._J61%2C_issued_1913.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "越界部分用边缘中位色填充",
    shareAlike: false,
  },
  // 算盘 · 写实照片印章
  "life-abacus": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Adding 123456789 to itself on abacus in left-to-right order - Step 18.jpg",
    author: "D Coetzee",
    license: "CC0",
    licenseUrl: "http://creativecommons.org/publicdomain/zero/1.0/deed.en",
    url: "https://commons.wikimedia.org/wiki/File%3AAdding_123456789_to_itself_on_abacus_in_left-to-right_order_-_Step_18.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a6/Adding_123456789_to_itself_on_abacus_in_left-to-right_order_-_Step_18.jpg/1280px-Adding_123456789_to_itself_on_abacus_in_left-to-right_order_-_Step_18.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "裁切框越界部分按边缘像素延展填充；浅色低彩背景落纸色（亮度>0.33、色度<45）",
    shareAlike: false,
  },
  // 指南针 · 写实照片印章
  "life-compass": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:Plastic-compass.jpg",
    author: "Evan-Amos",
    license: "Public domain",
    licenseUrl: "",
    url: "https://commons.wikimedia.org/wiki/File%3APlastic-compass.jpg",
    directUrl: "https://upload.wikimedia.org/wikipedia/commons/5/59/Plastic-compass.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    shareAlike: false,
  },
  // 钥匙 · AI 生成
  "life-key": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "turbo",
    generator: "Pollinations image API · model turbo",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 沙漏 · AI 生成
  "life-hourglass": {
    kind: "ai",
    sourceType: "AI 生成",
    model: "sana",
    generator: "Pollinations image API · model sana",
    sourceNote: "AI 文生图，白底/黑底物件照；非真实照片，不涉及第三方作者与许可。",
    shareAlike: false,
  },
  // 温度计 · 写实照片印章 · CC BY-SA 相同方式共享
  "life-thermometer": {
    kind: "photo",
    sourceType: "写实照片印章",
    title: "File:2023 Rtęciowy termometr lekarski.jpg",
    author: "Jacek Halicki",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    url: "https://commons.wikimedia.org/wiki/File%3A2023_Rt%C4%99ciowy_termometr_lekarski.jpg",
    directUrl: "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/65/2023_Rt%C4%99ciowy_termometr_lekarski.jpg/1280px-2023_Rt%C4%99ciowy_termometr_lekarski.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    modifications: "越界部分用边缘中位色填充",
    shareAlike: true,
  },
}

// 按印章 id 或名称解析署名：命中 36 枚印章返回记录，否则返回 null。
export function stampCreditFor(nameOrId) {
  const entry = stampEntry(nameOrId)
  if (!entry || !entry.id) return null
  return STAMP_CREDITS[entry.id] || null
}
