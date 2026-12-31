const api = require('../../utils/api');

const DEFAULT_CATEGORIES = ['全部','表面缺陷检测','尺寸测量','定位引导','读码识别','3D轮廓/拆垛','多工位复合方案'];
const token = () => getApp().globalData.useMock ? 'mock' : getApp().globalData.accessToken || '';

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
    const g = getApp().globalData;
    this.setData({keyword: '', activeCategory: '全部', useMock: !!g.useMock, isAdmin: g.userRole === 'ADMIN',
      priceNotice: g.useMock ? '模拟联调数据' : '报价详情按服务端授权展示'});
    this.loadList();
    if (g.pendingSolutionId && this.owner) {
      this.onSelect({currentTarget: {dataset: {id: g.pendingSolutionId}}});
      g.pendingSolutionId = null;
    }
  },
  loadList() {
    this.session = {};
    this.owner = token();
    this.setData({ items: [], detail: null, hasMore: false, loading: false, error: '' });
    if (!this.owner) return this.setData({ error: '请先登录' });
    this.loadMore();
  },
  onHide() {
    this.setData({ files: [], detailId: null });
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
      const result = await api.listSolutions(this.data.activeCategory === '全部' ? '' : this.data.activeCategory, this.data.keyword.trim(), items.length ? items[items.length - 1].id : null);
      if (session !== this.session || token() !== this.owner) return;
      if (result.code !== 0 || !result.data) throw new Error();
      this.setData({ items: items.concat(result.data.items), hasMore: result.data.has_more });
    } catch {
      if (session === this.session) this.setData({ error: '加载失败，请检查登录状态后重试', hasMore: true });
    } finally {
      if (session === this.session) this.setData({ loading: false });
    }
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
      const solution = result.data.solution;
      const files = [
        { label: 'HTML 方案', url: solution.html_url },
        { label: 'Word 方案书', url: solution.docx_url },
        { label: 'Excel BOM', url: solution.xlsx_url },
        { label: 'PPT 方案', url: solution.pptx_url }
      ].filter((f) => !!f.url);
      this.setData({ detail: solution, detailId: id, files: files, loadingDetail: false });
    } catch {
      if (session === this.session && this.selected === id) this.setData({ error: '方案不存在或无权查看' });
    }
  },
  onBack() {
    this.selected = null;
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
