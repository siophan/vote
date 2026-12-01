function chooseAddress() {
  return new Promise((resolve, reject) => {
    wx.chooseAddress({
      success: (a) =>
        resolve({
          name: a.userName,
          phone: a.telNumber,
          province: a.provinceName,
          city: a.cityName,
          district: a.countyName,
          detail: a.detailInfo
        }),
      fail: (err) => {
        const cancelled = err && /cancel/.test(err.errMsg || '')
        reject(new Error(cancelled ? '' : '需要收货地址才能兑换实物商品'))
      }
    })
  })
}

module.exports = { chooseAddress }
