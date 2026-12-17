function navigation(navTitle) {
  const info = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
  const statusHeight = info.statusBarHeight || 0
  const menu = wx.getMenuButtonBoundingClientRect && wx.getMenuButtonBoundingClientRect()
  const navHeight = menu && menu.top >= statusHeight && menu.height
    ? Math.max(44, (menu.top - statusHeight) * 2 + menu.height) : 52
  return { navTitle, statusHeight, navHeight }
}

function goBack() {
  if (getCurrentPages().length > 1) wx.navigateBack()
  else wx.switchTab({ url: '/pages/mine/mine' })
}

function support() {
  wx.navigateTo({ url: '/pages/support/support' })
}

function roleType(tab) {
  return tab === 'channel' ? 'CHANNEL_CENTER' : 'OPC_MANAGER'
}

function roleName(tab) {
  return tab === 'channel' ? '渠道服务商' : '主理人'
}

function areaLabel(region, community) {
  const city = region[1] === '市辖区' ? region[0] : region[1]
  return city + ' · ' + community
}

module.exports = { navigation, goBack, support, roleType, roleName, areaLabel }
