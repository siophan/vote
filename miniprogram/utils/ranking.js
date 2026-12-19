// Live scores move entries across offset boundaries. When a page overlaps
// the previous one, reload the visible range instead of skipping a work.
async function nextRanking(previous, size, read, active) {
  const start = previous.length
  const page = await read(start, size)
  if (!active()) return
  const ids = new Set(previous.map(row => row.id))
  const overlap = page.items.some(row => ids.has(row.id))
  if (start && (overlap || !page.items.length || (page.total != null && start + page.items.length > page.total))) {
    // Both endpoints support 100 rows. Bound recovery even if scores keep changing.
    const target = start + size
    const batch = Math.min(100, target)
    const rows = []
    ids.clear()
    let latest
    for (let offset = 0; offset < target; offset += batch) {
      latest = await read(offset, batch)
      if (!active()) return
      for (const row of latest.items) {
        if (!ids.has(row.id)) rows.push(row)
        ids.add(row.id)
      }
      if (!latest.more || !latest.items.length) break
    }
    // If the list moved again during recovery, stop at the last complete
    // page. A manual refresh can pick up a new snapshot.
    const more = rows.length >= target && (latest.more || rows.length > target)
    return { rows: rows.slice(0, target), total: latest.total, more }
  }
  return { rows: previous.concat(page.items), total: page.total, more: !!page.items.length && page.more }
}

module.exports = nextRanking
