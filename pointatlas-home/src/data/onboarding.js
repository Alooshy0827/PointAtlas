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
      text: '看到什么，指给我看，我讲给你听。',
      button: '开始',
      play: 'wave'
    },
    {
      id: 'child-camera',
      page: 'explore',
      selectors: ['#surface', '#empty', '#btn-album'],
      kind: 'info',
      title: '把镜头对准好玩的东西',
      text: '没有摄像头也没关系，点相册选一张图也行。',
      button: '好',
      play: 'point'
    },
    {
      id: 'child-tap',
      page: 'explore',
      selectors: ['#surface', '#try-coffee', '#empty'],
      kind: 'action',
      click: true,
      title: '点一下它！',
      text: '在画面里点一下你最好奇的地方，我马上飞过去看。',
      play: 'hop'
    },
    {
      id: 'child-island',
      page: 'explore',
      selectors: ['#island'],
      kind: 'info',
      title: '我在讲，你随时问',
      text: '我讲的时候，点下面的字就能接着问我。',
      button: '我在听',
      play: 'wave'
    },
    {
      id: 'child-voice',
      page: 'explore',
      selectors: ['#mic', '#radar-btn', '#dock'],
      kind: 'info',
      title: '还可以开口问',
      text: '按住麦克风说话，或者点「找宝藏点」，我帮你把整张图扫一遍。',
      button: '知道了',
      play: 'point'
    },
    {
      id: 'child-finish',
      page: 'explore',
      selectors: [],
      kind: 'info',
      title: '你完成第一次探索啦！',
      text: '每次探索都会自动收进手记，点顶栏的「手记」就能回看。',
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
      text: '探索是主界面；手记自动收录每次发现；藏宝图是出门寻宝的路线。',
      button: '下一步',
      play: 'point'
    },
    {
      id: 'parent-mode',
      page: 'explore',
      selectors: ['.topbar-mode'],
      kind: 'info',
      title: '儿童 / 家长模式',
      text: '默认是儿童模式：外链、发问、分享、清空都收起来了。切到家长模式要长按三秒再答一道加法。',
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
