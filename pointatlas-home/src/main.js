import { createApp } from 'vue'
import App from './App.vue'
import './styles/tokens.css'
import './styles/home.css'
import './styles/paper-sheets.css'   // 二级弹层纸质儿童风：必须排在 home.css 之后
import './styles/kid-mode.css'      // 儿童态基线（拍板版）：排在最后，覆盖前两份
import './styles/rest-reminder.css' // 护眼 / 时长提醒卡
import './styles/mode-switch.css'   // 模式切换时的内容过滤可视化
import './styles/point-start.css'
import './styles/atlas-journal.css'
import './styles/atlas-map.css'
import './styles/atlas-compact.css'
import './styles/atlas-reading.css'

createApp(App).mount('#app')
