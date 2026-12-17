const { campaignPage, open } = require('./common')
const api = require('../../utils/request')
const ui = require('../../utils/ui')

campaignPage('赛期总览', {
  catalog() { open('list') },
  detail(e) {
    const id = e.currentTarget.dataset.period
    open(this.data.periods[id - 1].events.length ? 'detail' : 'list', id)
  },
  async remind(e) {
    if (this.saving) return
    this.saving = true
    const period = this.data.periods[e.currentTarget.dataset.period - 1]
    try {
      const res = await api.request('/yangge/reservations/' + period.id, {
        method: period.saved ? 'DELETE' : 'PUT', auth: true
      })
      await this.refresh()
      if (!res.saved) return ui.toast('已取消预约')
      if (!wx.addPhoneCalendar) return ui.toast('已预约')
      if (await ui.confirm('已预约', '是否将开赛提醒添加到手机日历？', '添加')) {
        const startTime = Date.parse(period.startISO + 'T09:00:00+08:00') / 1000
        wx.addPhoneCalendar({ title: this.data.schedule.title + ' · ' + period.name + ' 开赛', startTime,
          endTime: startTime + 3600, alarm: true, alarmOffset: 0,
          fail: () => ui.toast('已预约，日历未添加') })
      }
    } catch (err) { ui.errorToast(err) }
    finally { this.saving = false }
  }
})
