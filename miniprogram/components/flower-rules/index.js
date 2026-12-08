const api = require('../../utils/request')
const { rulesParagraphs } = require('../../utils/flower-copy')
Component({
  data: { visible: false, paragraphs: [], error: '' },
  methods: {
    async open() {
      this.setData({ visible: true, paragraphs: [], error: '' })
      try { const res = await api.get('/flower-rules'); this.setData({ paragraphs: rulesParagraphs(res.rules) }) }
      catch (err) { this.setData({ error: err.message }) }
    },
    close() { this.setData({ visible: false }) },
    noop() {}
  }
})
