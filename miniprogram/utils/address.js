function chooseAddress() {
  return new Promise((resolve, reject) => {
    wx.chooseAddress({
      success: (a) => {
        if (!a.userName?.trim() || !a.telNumber?.trim() || !a.detailInfo?.trim()) {
          return reject(new Error('请补全收货人、手机号和详细地址'))
        }
        resolve({
          name: a.userName,
          phone: a.telNumber,
          province: a.provinceName,
          city: a.cityName,
          district: a.countyName,
          detail: a.detailInfo
        })
      },
      fail: (err) => {
        const cancelled = err && /cancel/.test(err.errMsg || '')
        reject(new Error(cancelled ? '' : '需要收货地址才能兑换实物商品'))
      }
    })
  })
}

// 兑换清单没有独立的结算页，提交前让用户确认使用哪个地址。
function chooseRedemptionAddress(saved) {
  if (!saved) return chooseAddress()
  return new Promise((resolve, reject) => {
    wx.showActionSheet({
      itemList: [`使用已选地址（${saved.name}，尾号${saved.phone.slice(-4)}）`, '选择其他收货地址'],
      success: ({ tapIndex }) => resolve(tapIndex === 0 ? saved : chooseAddress()),
      fail: () => reject(new Error(''))
    })
  })
}

module.exports = { chooseAddress, chooseRedemptionAddress }
