const api = require('../../utils/api');
const token = () => getApp().globalData.accessToken || '';

Page({
  data: { items: [], detail: null, hasMore: false, loading: false, error: '' },
  onShow() {
    this.session = {};
    this.owner = token();
    this.setData({ items: [], detail: null, hasMore: false, loading: false, error: '' });
    if (!this.owner) return this.setData({ error: '请先登录' });
    this.loadMore();
  },
  onHide() {
    this.session = null;
    this.owner = '';
    this.setData({ items: [], detail: null, error: '', hasMore: false });
  },
  async loadMore() {
    if (this.data.loading || !this.session) return;
    if (this.owner !== token()) return this.onShow();
    const session = this.session;
    const items = this.data.items;
    this.setData({ loading: true, error: '' });
    try {
      const result = await api.listSolutions('', '', items.length ? items[items.length - 1].id : null);
      if (session !== this.session || token() !== this.owner) return;
      if (result.code !== 0 || !result.data) throw new Error();
      this.setData({ items: items.concat(result.data.items), hasMore: result.data.has_more });
    } catch {
      if (session === this.session) this.setData({ error: '加载失败，请检查登录状态后重试', hasMore: true });
    } finally {
      if (session === this.session) this.setData({ loading: false });
    }
  },
  async onSelect(e) {
    if (token() !== this.owner) return this.onShow();
    const session = this.session;
    const id = e.currentTarget.dataset.id;
    this.selected = id;
    this.setData({ detail: null, error: '' });
    try {
      const result = await api.getSolutionDetail(id);
      if (session !== this.session || this.selected !== id || token() !== this.owner) return;
      if (result.code !== 0 || !result.data) throw new Error();
      this.setData({ detail: result.data.solution });
    } catch {
      if (session === this.session && this.selected === id) this.setData({ error: '方案不存在或无权查看' });
    }
  }
});
