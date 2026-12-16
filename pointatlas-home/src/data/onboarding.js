// 新手教程脚本：两套，按脚本连续播放（不再是「谁可见就弹谁」的 16 条散点提示）。
// 每一步的字段：
//   page      需要先切到哪一页（留空 = 当前页）
//   selectors 高亮目标，按顺序取第一个「存在且可见」的；留空 = 整屏压暗、卡片居中
//   kind      info = 点按钮继续；action = 目标上发生事件就自动前进
//   wait      action 步监听的 window 事件名
//   click     action 步点一下高亮目标就前进（与 wait 二选一或同时生效）
//   button    info 步按钮文案
//   play      看山这一步的动作（wave / point / happy / hop）
export const TUTORIALS = {
  // 儿童版：首启自动播放，看山带着走，每步一句话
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
      title: '左上角是三个页面',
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
      text: '现在右上角是「儿童」或看山头像。要看知乎原链接、使用家长搜索等，需要请家长点它并完成家长确认。',
      button: '继续',
      play: 'point'
    },
    {
      id: 'child-replay',
      page: 'explore',
      selectors: ['.topbar-replay'],
      kind: 'info',
      title: '这个小箭头是「重看教程」',
      text: '如果忘记了某个图标，点这里就能重新跟我走一遍。空间不够时，它只留下回转箭头图标。',
      button: '明白了',
      play: 'wave'
    },
    {
      id: 'child-camera',
      page: 'explore',
      selectors: ['#surface', '#empty', '#stage-tools'],
      kind: 'info',
      title: '把镜头对准好玩的东西',
      text: '看一看取景框。没有摄像头也没关系，可以从相册选图，也可以试试示例。',
      button: '好',
      play: 'point'
    },
    {
      id: 'child-tools',
      page: 'explore',
      selectors: ['#stage-tools'],
      kind: 'info',
      title: '画面下方的小工具',
      text: '相片图标是「从相册选图」，相机图标是「反转镜头」；拍下照片后还会出现回转箭头，点它回到实时画面。顶栏与画面里的按钮空间不够时，都会自动收成纯图标。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'child-tap',
      page: 'explore',
      selectors: ['#surface', '#try-coffee', '#empty'],
      kind: 'action',
      click: true,
      title: '点一下它！',
      text: '点一下画面里好奇的地方。没有照片时，点亮起来的咖啡杯，我带你探索这张示例图。',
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
      text: '有了新发现，点左上角的小本子，就能在手记里回看。',
      button: '继续探索',
      play: 'happy'
    }
  ],

  // 家长版：设置里主动观看，文字为主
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
      id: 'parent-search',
      page: 'explore',
      selectors: ['.topbar-search', '.topbar-search-mobile-toggle'],
      kind: 'info',
      title: '家长专属知乎搜索',
      text: '家长模式顶栏中间会出现知乎搜索框；手机窄屏先显示放大镜图标，点开后原位展开输入框，再点放大镜即可搜索知乎。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-mode',
      page: 'explore',
      selectors: ['.topbar-mode'],
      kind: 'info',
      title: '儿童 / 家长模式',
      text: '默认是儿童模式：点知乎外链会提醒先切到家长模式，发问、分享、清空都收起来了。切到家长模式要长按三秒再答一道加法。',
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
      selectors: ['#stage-tools', '#dock'],
      kind: 'info',
      title: '相机与提问按钮',
      text: '画面下端有选图、反转镜头与回到实时三个图标；点选物体后主内容框会立即出现，收集、识别、知乎检索与来源核验会显示在更大的工作台里。观点切换位于正文标题「观点 1 / 3」旁边。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-map',
      page: 'map',
      selectors: ['.tmd-guide'],
      kind: 'info',
      title: '藏宝图与知乎出处',
      text: '每一站都对应真实知乎原帖；看山会按孩子的好奇推荐下一站。发问与分享都要家长确认。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-outro',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '把设备交给孩子吧',
      text: '孩子第一次用会由看山带着走完一遍；家长版教程随时可以在设置里重看。',
      button: '开始使用',
      play: 'happy'
    }
  ]
}
