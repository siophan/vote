const api = require('./request')

function requestPayment(params) {
  return new Promise((resolve, reject) => {
    wx.requestPayment({
      timeStamp: params.timeStamp,
      nonceStr: params.nonceStr,
      package: params.package,
      signType: params.signType,
      paySign: params.paySign,
      success: () => resolve(),
      fail: (err) => {
        const e = new Error(/cancel/i.test((err && err.errMsg) || '') ? '' : '支付没有完成，请稍后重试')
        e.cancelled = /cancel/i.test((err && err.errMsg) || '')
        reject(e)
      }
    })
  })
}

function mockPay(orderId, payAmountText) {
  return new Promise((resolve, reject) => {
    wx.showModal({
      title: '模拟支付',
      content: `模拟支付 ¥${payAmountText}`,
      confirmText: '确认支付',
      confirmColor: '#d97945',
      success: (res) => {
        if (!res.confirm) {
          const e = new Error('')
          e.cancelled = true
          return reject(e)
        }
        api.post(`/pay/mock/${orderId}/succeed`).then(resolve, reject)
      },
      fail: () => {
        const e = new Error('')
        e.cancelled = true
        reject(e)
      }
    })
  })
}

/**
 * 为已创建的待付款订单发起支付，成功时 resolve 最新订单。
 * 用户取消时 reject 的 Error 带 cancelled = true（message 为空）。
 */
function payOrder(orderId, payAmountText) {
  return api.post(`/orders/${orderId}/pay`).then((params) => {
    if (params.mock) return mockPay(orderId, payAmountText)
    return requestPayment(params).then(() => api.post(`/orders/${orderId}/sync`))
  })
}

module.exports = { payOrder }
