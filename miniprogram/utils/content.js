const api = require('./request')
const { asset } = require('./assets')
const pending = {}

function content(name) {
  if (!pending[name]) {
    pending[name] = api.get('/content/' + name).then(r => r.content)
      .finally(() => { delete pending[name] })
  }
  return pending[name]
}

function imageUrl(file) { return /^https?:\/\//.test(file) ? file : asset(file) }

function showBrand(page) {
  return content('brand').then(brand => { page.setData({ brand, brandLogo: imageUrl(brand.logo) }); return brand }).catch(() => null)
}

module.exports = { content, imageUrl, showBrand }
