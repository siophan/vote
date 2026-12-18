// 底栏的页面，自定义 tabBar 和各 tab 页的高亮共用一份。须与 app.json 的 tabBar.list 一致。
const { SERVICES_ENABLED } = require('../config')

const ALL = [
  { pagePath: 'pages/home/home', text: '首页' },
  { pagePath: 'pages/events/events', text: '赛事' },
  { pagePath: 'pages/mall/mall', text: '商城' },
  { pagePath: 'pages/services/services', text: '服务', services: true },
  { pagePath: 'pages/mine/mine', text: '我的' }
]

const tabs = ALL.filter(tab => SERVICES_ENABLED || !tab.services)
  .map(({ pagePath, text }) => ({ pagePath, text, icon: pagePath.split('/')[1] }))

function tabIndex(route) {
  return tabs.findIndex(tab => tab.pagePath === route)
}

module.exports = { tabs, tabIndex }
