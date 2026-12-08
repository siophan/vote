function rulesParagraphs(rules) {
  const upload = rules.upload
  const like = rules.like
  const out = [
    `上传审核通过的视频，每条得 ${upload.amount} 朵小红花，一天最多发 ${upload.daily_limit} 条；坚持连续拍视频，还有连续打卡额外小红花。`
  ]
  if (rules.invite.inviter > 0 || rules.invite.invitee_first > 0) {
    out.push('转发邀请老朋友来拍视频，朋友第一次成功投稿，你能拿到邀请奖励；新朋友也有新人小红花礼包。')
  }
  // 服务端：第 liker_every*k 次点赞发 liker_amount 朵，且 k*liker_amount <= liker_daily_cap，
  // 所以每天能拿奖励的点赞止于第 liker_every*floor(cap/amount) 次
  const likeTimes = like.liker_amount > 0 ? Math.floor(like.liker_daily_cap / like.liker_amount) * like.liker_every : 0
  out.push(
    likeTimes > 0
      ? `朋友帮你点赞，你拿小红花；你帮别人点赞，每天前 ${likeTimes} 次点赞也能拿小红花。`
      : '朋友帮你点赞，你拿小红花。'
  )
  if (rules.share.amount > 0) out.push('把视频分享出去，有人通过你的链接点赞，还能额外拿分享小红花（一条视频有上限）。')
  if (rules.checkin.amount > 0) out.push('每天来小程序看一看，打卡也能领小红花。')
  out.push('比赛期间，点赞数决定本期人气排名，赢证书和实物奖品。赛后小红花仍可兑换好物，在龄花优选购买现金商品时最高可抵订单金额的 20%，实际抵扣以余额和商品上限为准。')
  out.push('温馨提示：本大赛免费参赛，无强制消费；禁止刷赞、刷邀请、多号作弊，违规将扣除小红花并取消参赛资格。')
  return out
}
module.exports = { rulesParagraphs }
