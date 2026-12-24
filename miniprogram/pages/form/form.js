const api = require('../../utils/api');

Page({
  data: {
    modes: ['2d_area', 'linescan', '3d_profile', 'multi_station'],
    modeLabels: ['2D 面阵检测/测量', '线阵/旋转线扫', '3D 轮廓与定位', '多工位复合方案'],
    modeIdx: 0,
    taskCategories: ['表面缺陷检测', '尺寸测量', '定位引导', '有无判断', '读码识别'],
    catIdx: 0,
    priceTiers: ['不限', '经济', '主流', '高端'],
    tierIdx: 0,
    dimensions_mm: '',
    accuracy_mm: '',
    motion_speed_ms: '',
    takt_rate: ''
  },
  onLoad() {
    api.getSchema().then((res) => {
      if (res && res.code === 0 && res.data) {
        this.setData({
          modes: res.data.scene_modes.map((m) => m.value),
          modeLabels: res.data.scene_modes.map((m) => m.label),
          taskCategories: res.data.task_categories || this.data.taskCategories,
          priceTiers: ['不限', ...(res.data.price_tiers || ['经济', '主流', '高端'])]
        });
      }
    }).catch(() => {});
  },
  onModeChange(e) { this.setData({ modeIdx: Number(e.detail.value) }); },
  onCatChange(e) { this.setData({ catIdx: Number(e.detail.value) }); },
  onTierChange(e) { this.setData({ tierIdx: Number(e.detail.value) }); },
  onInput(e) { this.setData({ [e.currentTarget.dataset.field]: e.detail.value }); },
  onSubmit() {
    const app = getApp();
    app.globalData.pendingRequirement = {
      mode: this.data.modes[this.data.modeIdx],
      categories: [this.data.taskCategories[this.data.catIdx]],
      dimensions_mm: this.data.dimensions_mm,
      accuracy_mm: this.data.accuracy_mm,
      motion_speed_ms: this.data.motion_speed_ms !== '' ? Number(this.data.motion_speed_ms) : null,
      takt_rate: this.data.takt_rate,
      price_tier: this.data.priceTiers[this.data.tierIdx] === '不限' ? '' : this.data.priceTiers[this.data.tierIdx]
    };
    wx.switchTab({ url: '/pages/chat/chat' });
  }
});
