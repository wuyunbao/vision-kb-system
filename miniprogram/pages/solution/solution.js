const api = require('../../utils/api');

Page({
  data: { items: [], detail: null },
  onShow() {
    api.listSolutions('', '').then((res) => {
      if (res && res.code === 0 && res.data) {
        this.setData({ items: res.data.items || [] });
      }
    }).catch(() => {});
  },
  onSelect(e) {
    const id = e.currentTarget.dataset.id;
    api.getSolutionDetail(id).then((res) => {
      if (res && res.code === 0 && res.data) {
        this.setData({ detail: res.data.solution || null });
      }
    }).catch(() => {});
  }
});
