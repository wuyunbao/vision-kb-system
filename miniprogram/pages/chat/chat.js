const api = require('../../utils/api');
const fmt = require('../../utils/format');

const QUICK_PROMPTS = [
  '帮我选一套金属外壳划痕检测方案',
  'FOV 120mm、最小缺陷 0.15mm，该选多少像素的相机？',
  '高反光金属表面适合哪种光源？'
];

Page({
  data: {
    userEmail: '',
    conversationId: '', revision: null, pending: false,
    categories: ['', '表面缺陷检测', '尺寸测量', '定位引导', '读码识别', '3D轮廓/拆垛', '故障排查/知识问答'],
    selectedCategory: '',
    useMock: false, historyList: [], showHistory: false,
    messages: [],
    inputText: '',
    loading: false,
    quickPrompts: QUICK_PROMPTS,
    scrollInto: '',
    lastFailed: null
  },

  onLoad() {
    this.ensureWelcome();
  },

  onShow() {
    const app = getApp();
    const g = app.globalData;
    const owner = g.useMock ? 'mock' : g.accessToken;
    if (this.owner !== owner) {
      this.owner = owner;
      this.session = {};
      this.setData({ conversationId: '', revision: null, pending: false, messages: [], loading: false, inputText: '', lastFailed: null,
        historyList: [], showHistory: false, userEmail: g.useMock ? '' : g.userEmail });
      this.ensureWelcome();
    }
    this.setData({ useMock: !!g.useMock, selectedCategory: g.selectedCategory || '' });
    if (g.pendingRequirement && !owner) return this.onGoLogin();
    if (app.globalData.pendingRequirement) {
      const req = app.globalData.pendingRequirement;
      app.globalData.pendingRequirement = null;
      const text = req.mode ? '请为以下需求选型：' + JSON.stringify(req) : fmt.buildRequirementSummary(req);
      this.sendMessage(text, req);
    }
  },

  onGoLogin() { wx.navigateTo({ url: '/pages/login/login' }); },
  onPickCategory(e) {
    const val = e.currentTarget.dataset.val;
    this.setData({ selectedCategory: val });
    getApp().globalData.selectedCategory = val;
  },
  async onToggleHistory() {
    const next = !this.data.showHistory;
    this.setData({ showHistory: next });
    if (next && getApp().globalData.accessToken) {
      try {
        const res = await api.listConversations();
        this.setData({ historyList: (res.data && res.data.items) || [] });
      } catch (_err) {}
    }
  },
  async onLoadConversation(e) {
    const id = e.currentTarget.dataset.id;
    try {
      const res = await api.getConversationDetail(id);
      this.session = {};
      const detail = res.data;
      if (!detail || res.code !== 0) throw new Error('无法读取会话');
      const msgs = (detail.messages || []).map(m => ({...m, solutionId: m.solution_id || null}));
      this.setData({ conversationId: detail.can_continue === false ? '' : id,
        revision: detail.can_continue === false ? null : detail.revision || null,
        pending: !!detail.pending_confirmation, messages: msgs, showHistory: false, loading: false });
      if (detail.can_continue === false) wx.showToast({ title: 'Web 历史仅供查看，发送将开启新会话', icon: 'none' });
    } catch (err) {
      wx.showToast({ title: err.message || '加载失败', icon: 'none' });
    }
  },
  ensureWelcome() {
    if (this.data.messages.length) return;
    this.setData({
      messages: [{
        role: 'assistant',
        content: '我是工业机器视觉选型助手。请描述工件、视野 FOV、最小缺陷/公差、工作距离与节拍，我会先做可行性核验，再做公式核算与 14 品牌硬件选型。\n缺少参数时我会列出追问清单，不会编造默认值。',
        time: fmt.formatTime(),
        verdict: '',
        model: '',
        solutionId: null
      }]
    });
  },

  onInput(e) { this.setData({ inputText: e.detail.value }); },

  onSend() {
    const text = (this.data.inputText || '').trim();
    if (!text || this.data.loading) return;
    this.setData({ inputText: '' });
    this.sendMessage(text, null);
  },

  onQuickTap(e) {
    if (this.data.loading) return;
    this.sendMessage(e.currentTarget.dataset.text, null);
  },

  onNewConversation() {
    this.session = {};
    this.setData({ loading: false });
    this.setData({ conversationId: '', revision: null, pending: false, messages: [], lastFailed: null });
    this.ensureWelcome();
    wx.showToast({ title: '已开启新对话', icon: 'none' });
  },

  sendMessage(text, requirement) {
    if (this.data.loading) return;
    if (!this.owner) { getApp().globalData.pendingRequirement = requirement; return this.onGoLogin(); }
    if (this.data.selectedCategory) text = '【场景分类：' + this.data.selectedCategory + '】' + text;
    const userMsg = { role: 'user', content: text, time: fmt.formatTime(), structuredParams: requirement || null };
    this.setData({ messages: this.data.messages.concat([userMsg]), lastFailed: null });
    this.scrollToBottom();
    this.requestReply(text, requirement);
  },

  onConfirm() {
    if (this.data.pending && !this.data.loading) this.requestReply('确认生成方案', null, 'confirm');
  },

  requestReply(text, requirement, action) {
    this.setData({ loading: true });
    this.scrollToBottom();
    // 表单产出的是 RequirementInput（fov_x_mm/min_defect_mm/wd_mm...），必须放在 requirement 字段，
    // structured_params 是另一套 StructuredRequirement 契约（mode/categories/...），混用会被后端静默丢弃。
    const session = this.session;
    api.sendChat({
      conversation_id: this.data.conversationId || null,
      revision: this.data.revision, action,
      client_type: 'miniprogram',
      message: text,
      requirement: requirement && !requirement.mode ? requirement : null,
      structured_params: requirement && requirement.mode ? requirement : null
    }).then((res) => {
      if (session !== this.session) return;
      if (res && res.data && res.data.conversation_id) {
        this.setData({conversationId: res.data.conversation_id,
          revision: res.data.revision || null, pending: !!res.data.pending_confirmation});
      }
      if (!res || res.code !== 0) {
        throw new Error((res && res.message) || '服务返回异常');
      }
      const d = res.data || {};
      const reply = {
        role: 'assistant',
        content: fmt.plainText(d.reply_markdown || res.message || '暂无回复'),
        time: fmt.formatTime(),
        verdict: d.verdict || '',
        model: d.model || '',
        solutionId: d.solution_id || null
      };
      const convId = d.conversation_id || this.data.conversationId;

      this.setData({ messages: this.data.messages.concat([reply]), conversationId: convId, loading: false });
      this.scrollToBottom();
    }).catch((err) => {
      if (session !== this.session) return;
      this.setData({ pending: false });
      const failed = {
        role: 'assistant',
        content: '请求失败：' + ((err && err.message) || '未知错误'),
        time: fmt.formatTime(),
        failed: true
      };
      this.setData({
        messages: this.data.messages.concat([failed]),
        loading: false,
        lastFailed: action ? null : { text: text, structuredParams: requirement || null }
      });
      this.scrollToBottom();
    });
  },

  onRetry() {
    const failed = this.data.lastFailed;
    if (!failed || this.data.loading) return;
    const messages = this.data.messages.slice();
    if (messages.length && messages[messages.length - 1].failed) messages.pop();
    this.setData({ messages: messages, lastFailed: null });
    this.requestReply(failed.text, failed.structuredParams);
  },

  onViewSolution(e) {
    const id = e.currentTarget.dataset.id;
    getApp().globalData.pendingSolutionId = id;
    wx.switchTab({ url: '/pages/solution/solution' });
  },

  scrollToBottom() {
    this.setData({ scrollInto: '' }, () => {
      this.setData({ scrollInto: 'msg-end' });
    });
  }
});
