// 大字模式：页面 onShow 时读取无障碍设置，给根节点加 large 类。
// 用法：Page(Object.assign({}, largeText.mixin, {...}))；页面自己有 onShow 的，
// 在 onShow 开头调用 largeText.mixin.onShow.call(this)（Page() 不会合并普通对象里的生命周期）。
const access = require('./accessibility')

const mixin = {
  onShow() {
    this.setData({ largeText: !!access.read().large_text })
  }
}

module.exports = { mixin }
