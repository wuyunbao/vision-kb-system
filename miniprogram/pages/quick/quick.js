const api = require('../../utils/api');

Page({
  data: {
    modes: [
      { value: '2d_area', label: '2D 面阵' },
      { value: 'linescan', label: '线阵线扫' },
      { value: '3d_profile', label: '3D 轮廓' },
      { value: 'code_reading', label: '读码识别' }
    ],
    solutionCategories: ['表面缺陷检测', '尺寸测量', '定位引导', '读码识别', '3D轮廓/拆垛', '多工位复合方案'],
    mode: '2d_area',
    category: '表面缺陷检测',
    fovX: '',
    minDefect: '',
    wdMm: '',
    motionSpeed: '',
    material: '',
    oversampling: 3,
    checking: false,
    verdictTitle: '',
    verdictMsg: ''
  },
  async onLoad() {
    try {
      const res = await api.getSchema();
      if (res && res.data && Array.isArray(res.data.solution_categories)) {
        this.setData({ solutionCategories: res.data.solution_categories.filter((c) => c !== '未分类') });
      }
    } catch (_err) {
      // 保留本地静态枚举兜底
    }
  },
  onSelectMode(e) { this.setData({ mode: e.currentTarget.dataset.val, verdictMsg: '' }); },
  onSelectCategory(e) { this.setData({ category: e.currentTarget.dataset.val }); },
  onSelectK(e) { this.setData({ oversampling: Number(e.currentTarget.dataset.val) }); },
  onInput(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value, verdictMsg: '' }); },
  _buildRequirement() {
    const d = this.data;
    return {
      scene_mode: d.mode,
      task_type: d.category === '尺寸测量' ? 'measurement' : d.category === '定位引导' ? 'positioning' : d.category === '读码识别' ? 'recognition' : 'detection',
      fov_x_mm: d.fovX ? Number(d.fovX) : null,
      min_defect_mm: d.category !== '尺寸测量' && d.minDefect ? Number(d.minDefect) : null,
      tolerance_mm: d.category === '尺寸测量' && d.minDefect ? Number(d.minDefect) : null,
      wd_mm: d.wdMm ? Number(d.wdMm) : null,
      motion_speed_mm_s: d.motionSpeed !== '' ? Number(d.motionSpeed) : null,
      material: d.material.trim(),
      oversampling_factor: d.oversampling
    };
  },
  async onCheckFeasibility() {
    this.setData({ checking: true, verdictMsg: '' });
    try {
      const res = await api.evaluateFeasibility(this._buildRequirement());
      const v = res.data || {};
      const details = (v.follow_up_questions && v.follow_up_questions.length ? v.follow_up_questions : v.reasons) || [];
      this.setData({ verdictTitle: v.title || '预检结果', verdictMsg: details.join('；') || '参数齐备且物理可行' });
    } catch (err) {
      this.setData({ verdictTitle: '校验提示', verdictMsg: err.message });
    } finally {
      this.setData({ checking: false });
    }
  },
  onSubmitForm() {
    const app = getApp();
    app.globalData.selectedCategory = this.data.category;
    app.globalData.pendingRequirement = {
      mode: this.data.mode,
      categories: [this.data.category],
      dimensions_mm: this.data.fovX ? `${this.data.fovX}` : '',
      accuracy_mm: this.data.minDefect,
      wd_mm: this.data.wdMm,
      motion_speed_ms: this.data.motionSpeed !== '' ? Number(this.data.motionSpeed) / 1000 : null,
      material: this.data.material,
      oversampling_factor: this.data.oversampling
    };
    wx.switchTab({ url: '/pages/chat/chat' });
  }
});
