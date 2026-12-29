const api = require('../../utils/api');

const DEFAULT_CATEGORIES = ['全部'];

Page({
  data: {
    useMock: true,
    categories: DEFAULT_CATEGORIES,
    activeCategory: '全部',
    keyword: '',
    items: [],
    loadingList: false,
    listError: '',
    detail: null,
    detailId: null,
    loadingDetail: false,
    priceNotice: '',
    files: []
  },

  onLoad() {
    const app = getApp();
    const isAdmin = app.globalData.userRole === 'ADMIN';
    this.setData({
      priceNotice: isAdmin ? '管理员视图：可查看完整价格信息' : '普通用户视图：单价字段已脱敏，仅展示价格档位'
    });
    this.loadCategories();
  },

  loadCategories() {
    api.getSchema().then((res) => {
      if (!res || res.code !== 0 || !res.data) return;
      const list = res.data.solution_categories || [];
      if (!list.length) return;
      const categories = ['全部'].concat(list);
      const active = categories.indexOf(this.data.activeCategory) >= 0 ? this.data.activeCategory : '全部';
      this.setData({ categories: categories, activeCategory: active });
    }).catch(() => {});
  },

  onShow() {
    const app = getApp();
    this.setData({ useMock: !!app.globalData.useMock });
    this.loadList();
    if (app.globalData.pendingSolutionId) {
      const id = app.globalData.pendingSolutionId;
      app.globalData.pendingSolutionId = null;
      this.openDetail(id);
    }
  },

  loadList() {
    const category = this.data.activeCategory === '全部' ? '' : this.data.activeCategory;
    this.setData({ loadingList: true, listError: '' });
    api.listSolutions(category, this.data.keyword).then((res) => {
      if (!res || res.code !== 0) {
        throw new Error((res && res.message) || '方案列表加载失败');
      }
      const data = res.data || {};
      this.setData({ items: data.items || [], loadingList: false });
    }).catch((err) => {
      this.setData({ loadingList: false, listError: (err && err.message) || '加载失败' });
    });
  },

  onKeywordInput(e) { this.setData({ keyword: e.detail.value }); },

  onSearch() {
    this.setData({ detail: null });
    this.loadList();
  },

  onCategoryTap(e) {
    const category = e.currentTarget.dataset.category;
    if (category === this.data.activeCategory) return;
    this.setData({ activeCategory: category, detail: null });
    this.loadList();
  },

  onSelect(e) {
    this.openDetail(e.currentTarget.dataset.id);
  },

  openDetail(id) {
    this.setData({ loadingDetail: true });
    api.getSolutionDetail(id).then((res) => {
      if (!res || res.code !== 0 || !res.data || !res.data.solution) {
        throw new Error((res && res.message) || '方案不存在');
      }
      const solution = res.data.solution;
      const files = [
        { label: 'HTML 方案', url: solution.html_url },
        { label: 'Word 方案书', url: solution.docx_url },
        { label: 'Excel BOM', url: solution.xlsx_url },
        { label: 'PPT 方案', url: solution.pptx_url }
      ].filter((f) => !!f.url);
      this.setData({ detail: solution, detailId: id, files: files, loadingDetail: false });
      wx.pageScrollTo({ scrollTop: 0, duration: 0 });
    }).catch((err) => {
      this.setData({ loadingDetail: false });
      wx.showToast({ title: (err && err.message) || '方案加载失败', icon: 'none' });
    });
  },

  onBack() {
    this.setData({ detail: null, detailId: null, files: [] });
  },

  onCopyLink(e) {
    const url = e.currentTarget.dataset.url;
    if (!url) return;
    wx.setClipboardData({
      data: url,
      success() { wx.showToast({ title: '链接已复制，可在浏览器打开', icon: 'none' }); }
    });
  },

  onRetryList() { this.loadList(); }
});
