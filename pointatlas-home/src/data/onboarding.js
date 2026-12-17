// 教程脚本：按页面给儿童与家长各一套，按脚本连续播放（不再是「谁可见就弹谁」的 16 条散点提示）。
// 每一步的字段：
//   page      需要先切到哪一页（留空 = 当前页）
//   selectors 高亮目标，按顺序取第一个「存在且可见」的；留空 = 整屏压暗、卡片居中
//   kind      info = 点按钮继续；action = 目标上发生事件就自动前进
//   wait      action 步监听的 window 事件名
//   click     action 步点一下高亮目标就前进（与 wait 二选一或同时生效）
//   button    info 步按钮文案
//   play      看山这一步的动作（wave / point / happy / hop）
export const TUTORIALS = {
  // 儿童版：从顶栏主动打开，看山带着走，每步一句话
  child: [
    {
      id: 'child-hello',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '我是刘看山！',
      text: '看到什么，指给我看，我讲给你听。第一次用，我会把每个按钮都指给你看。',
      button: '开始',
      play: 'wave'
    },
    {
      id: 'child-tabs',
      page: 'explore',
      selectors: ['.switcher'],
      kind: 'info',
      title: '从顶部切换三个页面',
      text: '气泡图标是「探索」，本子图标是「手记」，指南针图标是「藏宝图」。屏幕窄时只显示图标，记住形状就好。',
      button: '知道了',
      play: 'point'
    },
    {
      id: 'child-mode',
      page: 'explore',
      selectors: ['.topbar-mode'],
      kind: 'info',
      title: '右上角是儿童 / 家长模式',
      text: '右上角有「儿童」或看山头像。想打开知乎原文时，请家长点这里，切换到家长模式。',
      button: '继续',
      play: 'point'
    },
    {
      id: 'child-replay',
      page: 'explore',
      selectors: ['.topbar-replay'],
      kind: 'info',
      title: '这个小箭头是「教程」',
      text: '点这里可以打开或收起教程，不同页面会教对应页面的用法。下次打开会接着上次的步骤，屏幕窄时只显示回转箭头。',
      button: '明白了',
      play: 'wave'
    },
    {
      id: 'child-camera',
      page: 'explore',
      selectors: ['.ps-photo', '#surface', '#empty', '#stage-tools'],
      kind: 'info',
      title: '选一处你想问的细节',
      text: '先看看照片里藏了什么。即使叫不出它的名字，指给我看就行。',
      button: '好',
      play: 'point'
    },
    {
      id: 'child-tools',
      page: 'explore',
      selectors: ['.ps-media', '#stage-tools'],
      kind: 'info',
      title: '也可以用自己的照片',
      text: '相片图标是「从相册选图」。点相机图标可以「打开相机」，再点就能「反转镜头」。拍照后，点回转箭头回到实时画面。空间不够时只显示纯图标。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'child-tap',
      page: 'explore',
      selectors: ['.ps-photo', '#surface', '#try-coffee', '#empty'],
      kind: 'action',
      click: true,
      title: '点一下它！',
      text: '点一下画面里好奇的地方。每处都能点，试试你最想问的那一处。',
      play: 'hop'
    },
    {
      id: 'child-island',
      page: 'explore',
      selectors: ['#sheet', '#island', '#chat-toggle', '#stage-tools'],
      kind: 'info',
      title: '到这里看答案',
      text: '点好照片，来这里看答案。「观点」旁的左右圆钮可以切换不同答主。',
      button: '我在听',
      play: 'wave'
    },
    {
      id: 'child-voice',
      page: 'explore',
      selectors: ['#voice-dock', '#dock', '#mic', '#chat-toggle', '#stage-tools'],
      kind: 'info',
      title: '还可以开口或打字问',
      text: '手机上先点「对话」。看完答案后，按住麦克风说话，或者打字问我。',
      button: '知道了',
      play: 'point'
    },
    {
      id: 'child-more',
      page: 'explore',
      selectors: ['.dock-above', '#chat-toggle', '#island', '#stage-tools'],
      kind: 'info',
      title: '接着问，接着找',
      text: '打开对话，点小问题就能接着问。想在照片里找更多细节，可以点「找宝藏点」。',
      button: '继续',
      play: 'point'
    },
    {
      id: 'child-finish',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '轮到你来探索啦！',
      text: '有了新发现，点顶部的小本子，就能在手记里回看。',
      play: 'happy'
    }
  ],

  // 家长版：顶栏与设置共用进度
  parent: [
    {
      id: 'parent-intro',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '一分钟了解指间万象',
      text: '孩子指什么，看山讲什么：拍一张图、点一下好奇的地方，看山给出讲解与知乎出处。',
      button: '下一步',
      play: 'wave'
    },
    {
      id: 'parent-tabs',
      page: 'explore',
      selectors: ['.switcher'],
      kind: 'info',
      title: '三个页面',
      text: '探索（气泡图标）是主界面；手记（本子图标）自动收录每次发现；藏宝图（指南针图标）是出门寻宝的路线。窄屏会自动只显示图标。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-replay',
      page: 'explore',
      selectors: ['.topbar-replay'],
      kind: 'info',
      title: '随时继续教程',
      text: '再点「教程」可以暂停。回到探索页再点一次，就能接着看。手记和藏宝图也各有自己的教程。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-mode',
      page: 'explore',
      selectors: ['.topbar-mode'],
      kind: 'info',
      title: '儿童 / 家长模式',
      text: '默认是儿童模式。点知乎外链会提醒先切到家长模式，发问、分享、清空都收起来了。切到家长模式要长按三秒，再解一道方程。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-settings',
      page: 'explore',
      selectors: ['.topbar-settings'],
      kind: 'info',
      title: '设置与家长控制',
      text: '声音、讲解风格、提问频次都在这里；数据只存在这台设备上，可以随时重看教程。',
      button: '下一步',
      play: 'wave'
    },
    {
      id: 'parent-explore',
      page: 'explore',
      selectors: ['.ps-media', '#stage-tools', '#dock'],
      kind: 'info',
      title: '相机与提问按钮',
      text: '点相片选图，点相机打开相机，再点可反转镜头。点选物体后，可以看到识别和查找出处的过程。点「看依据」可对照引用片段。若有多位答主，可在正文标题旁切换观点。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-map',
      page: 'map',
      selectors: ['.tmd-guide'],
      kind: 'info',
      title: '藏宝图与知乎出处',
      text: '找到合适的知乎原帖时，线索卡会列出答主和出处。看山会根据孩子的兴趣推荐下一站。发问与分享由家长决定。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-outro',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '把设备交给孩子吧',
      text: '切回儿童模式后，孩子可以点「教程」跟着看山试一试。家长版可从探索页顶部或设置里重看。',
      play: 'happy'
    }
  ],

  // 儿童·手记页教程：在手记页点顶栏教程打开
  'child-journal': [
    {
      id: 'journal-hello',
      page: 'journal',
      selectors: ['.jnl-cover'],
      kind: 'info',
      title: '这是你的探索手记',
      text: '每次拍照提问的小发现，都会收进这本手记里。有记录时能看到篇数，空着时也没关系，先去探索就好。',
      button: '下一步',
      play: 'wave'
    },
    {
      id: 'journal-collect',
      page: 'journal',
      selectors: ['.jnl-side', '.jnl-authors-bar', '.jnl-stampbook'],
      kind: 'info',
      title: '答主和邮票册都在这里',
      text: '这里记着带你发现的知乎答主，还能收集邮票。点邮票册可以全屏展开，把收集到的邮票都看一遍。',
      button: '知道了',
      play: 'point'
    },
    {
      id: 'journal-main',
      page: 'journal',
      selectors: ['.jnl-calendar-shell', '.jnl-filters', '.jnl-empty', '.jnl-main'],
      kind: 'info',
      title: '手账正文和月历',
      text: '上面能按条件筛选手记，下面的月历会把每天的发现标出来，点一天就能打开看。要是筛空了，点「查看全部手记」就能回来。',
      button: '继续',
      play: 'point'
    },
    {
      id: 'journal-today',
      page: 'journal',
      selectors: ['.jnl-calendar-today', '.jnl-empty .jnl-first-actions', '.jnl-main'],
      kind: 'info',
      title: '回到今天，或拍第一件好奇',
      text: '在月历里翻远了，点「回到今天」就能跳回来。手记还空着的话，点「去拍第一件好奇的东西」，看山陪你开始第一页。',
      button: '好',
      play: 'point'
    },
    {
      id: 'journal-finish',
      page: 'journal',
      selectors: [],
      kind: 'info',
      title: '手记看完啦，接着探索吧！',
      text: '点顶部的「探索」去拍照提问，点「藏宝图」去出门寻宝。想再看手记的用法，随时点顶部的「教程」。',
      play: 'happy'
    }
  ],

  // 儿童·藏宝图页教程：在藏宝图页点顶栏教程打开
  'child-map': [
    {
      id: 'map-hello',
      page: 'map',
      selectors: ['.tmd-banner'],
      kind: 'info',
      title: '欢迎来到知乎藏宝图',
      text: '顶上这条横幅告诉你现在走到第几单元、这一站去哪里寻宝。',
      button: '下一步',
      play: 'wave'
    },
    {
      id: 'map-side',
      page: 'map',
      selectors: ['.tmd-side', '.tmd-mobile-bar'],
      kind: 'info',
      title: '我找到了多少宝藏？',
      text: '这里记录着你找到了多少宝藏。手机上点「我的进度」就能看到。',
      button: '知道了',
      play: 'point'
    },
    {
      id: 'map-path',
      page: 'map',
      selectors: ['.tmd-path', '.tmd-guide'],
      kind: 'info',
      title: '沿着路线一站一站找',
      text: '点一下路线上的圆钮，就能看这一站要找什么。',
      button: '继续',
      play: 'point'
    },
    {
      id: 'map-next',
      page: 'map',
      selectors: ['.tmd-guide', '.tmd-path'],
      kind: 'info',
      title: '看山推荐的下一站',
      text: '金色圆圈标出下一站。点「看线索」了解目标，再点「领任务出发」去拍照。',
      button: '明白了',
      play: 'point'
    },
    {
      id: 'map-chest',
      page: 'map',
      selectors: ['.tmd-chest', '.tmd-nodes'],
      kind: 'info',
      title: '路线终点有宝箱',
      text: '每点亮一处宝藏，就离终点宝箱更近一步。点宝箱能打开你的寻宝手账，看看这一路的收获。',
      button: '好',
      play: 'point'
    },
    {
      id: 'map-finish',
      page: 'map',
      selectors: [],
      kind: 'info',
      title: '带上藏宝图，出发去寻宝吧！',
      text: '点顶部的「探索」拍下身边的东西，就能回来点亮宝藏。想再看藏宝图的用法，点顶部的「教程」就行。',
      play: 'happy'
    }
  ]
}
