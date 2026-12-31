const api = require('../../utils/api');

const TASK_OPTIONS = [
  { value: 'detection', label: '表面缺陷检测' },
  { value: 'measurement', label: '尺寸测量' },
  { value: 'positioning', label: '定位引导' },
  { value: 'recognition', label: '读码 / 字符识别' }
];

const NUMERIC_FIELDS = [
  { key: 'fov_x_mm', label: '视野宽度 FOV_X', unit: 'mm', placeholder: '如 120' },
  { key: 'fov_y_mm', label: '视野高度 FOV_Y（可选）', unit: 'mm', placeholder: '如 90' },
  { key: 'min_defect_mm', label: '最小缺陷 / 最小特征', unit: 'mm', placeholder: '如 0.15' },
  { key: 'tolerance_mm', label: '尺寸公差带 T（测量任务）', unit: 'mm', placeholder: '±0.05 填 0.10' },
  { key: 'wd_mm', label: '工作距离 WD', unit: 'mm', placeholder: '如 300' },
  { key: 'motion_speed_mm_s', label: '拍摄时运动速度（静止填 0）', unit: 'mm/s', placeholder: '如 200' },
  { key: 'takt_s', label: '单件节拍', unit: 's/件', placeholder: '如 1.5' },
  { key: 'shots_per_part', label: '单件拍摄次数', unit: '次', placeholder: '默认 1' }
];

const DEFAULT_FORM = {
  scene_mode: '2d_area',
  task_type: 'detection',
  geometry: 'flat',
  material: 'diffuse_metal',
  price_tier: '',
  raw_question: ''
};

function buildInitialForm() {
  const form = Object.assign({}, DEFAULT_FORM);
  NUMERIC_FIELDS.forEach((f) => { form[f.key] = ''; });
  return form;
}

Page({
  data: {
    useMock: true,
    numericFields: NUMERIC_FIELDS,
    form: buildInitialForm(),
    errors: {},
    options: {
      sceneModes: [{ value: '2d_area', label: '2D 面阵检测/测量' }],
      tasks: TASK_OPTIONS,
      materials: [{ value: 'diffuse_metal', label: '漫反射金属/铸件' }],
      geometries: [{ value: 'flat', label: '平面/板材/PCB' }],
      priceTiers: ['不限', '经济', '主流', '高端']
    },
    idx: { scene: 0, task: 0, material: 0, geometry: 0, tier: 0 }
  },

  onLoad() {
    const app = getApp();
    this.setData({ useMock: !!app.globalData.useMock });
    const draft = wx.getStorageSync('vk_form_draft');
    if (draft && draft.form) {
      this.setData({ form: Object.assign(buildInitialForm(), draft.form) });
    }
    this.loadSchema();
  },

  onShow() {
    this.setData({ useMock: !!getApp().globalData.useMock });
  },

  loadSchema() {
    api.getSchema().then((res) => {
      if (!res || res.code !== 0 || !res.data) return;
      const d = res.data;
      const sceneModes = d.scene_modes && d.scene_modes.length ? d.scene_modes : this.data.options.sceneModes;
      const materials = d.materials && d.materials.length ? d.materials : this.data.options.materials;
      const geometries = d.geometries && d.geometries.length ? d.geometries : this.data.options.geometries;
      const priceTiers = ['不限'].concat(d.price_tiers && d.price_tiers.length ? d.price_tiers : ['经济', '主流', '高端']);
      const idx = {
        scene: Math.max(0, sceneModes.findIndex((m) => m.value === this.data.form.scene_mode)),
        task: Math.max(0, TASK_OPTIONS.findIndex((t) => t.value === this.data.form.task_type)),
        material: Math.max(0, materials.findIndex((m) => m.value === this.data.form.material)),
        geometry: Math.max(0, geometries.findIndex((g) => g.value === this.data.form.geometry)),
        tier: Math.max(0, priceTiers.indexOf(this.data.form.price_tier || '不限'))
      };
      this.setData({
        options: { sceneModes, tasks: TASK_OPTIONS, materials, geometries, priceTiers },
        idx
      });
    }).catch(() => {});
  },

  onSceneChange(e) {
    const i = Number(e.detail.value);
    this.setData({ 'idx.scene': i, 'form.scene_mode': this.data.options.sceneModes[i].value });
  },
  onTaskChange(e) {
    const i = Number(e.detail.value);
    this.setData({ 'idx.task': i, 'form.task_type': this.data.options.tasks[i].value });
  },
  onMaterialChange(e) {
    const i = Number(e.detail.value);
    this.setData({ 'idx.material': i, 'form.material': this.data.options.materials[i].value });
  },
  onGeometryChange(e) {
    const i = Number(e.detail.value);
    this.setData({ 'idx.geometry': i, 'form.geometry': this.data.options.geometries[i].value });
  },
  onTierChange(e) {
    const i = Number(e.detail.value);
    const tier = this.data.options.priceTiers[i];
    this.setData({ 'idx.tier': i, 'form.price_tier': tier === '不限' ? '' : tier });
  },
  onInput(e) {
    const field = e.currentTarget.dataset.field;
    const patch = {};
    patch['form.' + field] = e.detail.value;
    patch['errors.' + field] = '';
    patch['errors._form'] = '';
    this.setData(patch);
  },

  validate() {
    const form = this.data.form;
    const errors = {};
    NUMERIC_FIELDS.forEach((f) => {
      const raw = String(form[f.key] === undefined || form[f.key] === null ? '' : form[f.key]).trim();
      if (raw === '') return;
      const value = Number(raw);
      if (isNaN(value)) {
        errors[f.key] = '请输入数字';
        return;
      }
      if (f.key === 'motion_speed_mm_s' && value < 0) errors[f.key] = '运动速度不能小于 0';
      if (f.key === 'shots_per_part' && (value < 1 || Math.floor(value) !== value)) errors[f.key] = '拍摄次数需为 ≥1 的整数';
      if (f.key !== 'motion_speed_mm_s' && f.key !== 'shots_per_part' && value <= 0) errors[f.key] = '必须大于 0';
    });
    const hasFov = String(form.fov_x_mm || '').trim() !== '';
    const hasText = String(form.raw_question || '').trim() !== '';
    if (!hasFov && !hasText) {
      errors._form = '请填写需求描述，或至少填写视野宽度 FOV_X（缺参时助手会追问，不会编造默认值）';
    }
    return errors;
  },

  buildPayload() {
    const form = this.data.form;
    const payload = {
      scene_mode: form.scene_mode,
      task_type: form.task_type,
      geometry: form.geometry,
      material: form.material,
      raw_question: String(form.raw_question || '').trim()
    };
    NUMERIC_FIELDS.forEach((f) => {
      const raw = String(form[f.key] === undefined || form[f.key] === null ? '' : form[f.key]).trim();
      if (raw !== '') payload[f.key] = Number(raw);
    });
    if (form.price_tier) payload.price_tier = form.price_tier;
    return payload;
  },

  onSaveDraft() {
    wx.setStorageSync('vk_form_draft', { form: this.data.form, savedAt: Date.now() });
    wx.showToast({ title: '草稿已保存', icon: 'success' });
  },

  onReset() {
    const form = buildInitialForm();
    const idx = { scene: 0, task: 0, material: 0, geometry: 0, tier: 0 };
    wx.removeStorageSync('vk_form_draft');
    this.setData({ form, idx, errors: {} });
    wx.showToast({ title: '已清空', icon: 'none' });
  },

  toggleMock() {
    const app = getApp();
    app.setMock(!app.globalData.useMock);
    this.setData({ useMock: app.globalData.useMock });
    this.loadSchema();
  },

  onSubmit() {
    const errors = this.validate();
    if (Object.keys(errors).length) {
      this.setData({ errors });
      wx.showToast({ title: errors._form || '请检查标红字段', icon: 'none' });
      return;
    }
    const payload = this.buildPayload();
    const app = getApp();
    app.globalData.pendingRequirement = payload;
    wx.setStorageSync('vk_form_draft', { form: this.data.form, savedAt: Date.now() });
    this.setData({ errors: {} });
    wx.switchTab({ url: '/pages/chat/chat' });
  }
});
