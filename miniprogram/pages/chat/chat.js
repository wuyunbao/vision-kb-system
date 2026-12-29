const api = require('../../utils/api');
const fmt = require('../../utils/format');

const QUICK_PROMPTS = [
  '帮我选一套金属外壳划痕检测方案',
  'FOV 120mm、最小缺陷 0.15mm，该选多少像素的相机？',
  '高反光金属表面适合哪种光源？'
];

Page({
  data: {
    useMock: true,
    messages: [],
    inputText: '',
    loading: false,
    conversationId: '',
    quickPrompts: QUICK_PROMPTS,
    scrollInto: '',
    lastFailed: null
  },

  onLoad() {
    const saved = wx.getStorageSync('vk_conversation_id') || '';
    this.setData({ conversationId: saved });
    this.ensureWelcome();
  },

  onShow() {
    const app = getApp();
    this.setData({ useMock: !!app.globalData.useMock });
    if (app.globalData.pendingRequirement) {
      const req = app.globalData.pendingRequirement;
      app.globalData.pendingRequirement = null;
      this.sendMessage(fmt.buildRequirementSummary(req), req);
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
    wx.removeStorageSync('vk_conversation_id');
    this.setData({ conversationId: '', messages: [], lastFailed: null });
    this.ensureWelcome();
    wx.showToast({ title: '已开启新对话', icon: 'none' });
  },

  sendMessage(text, requirement) {
    if (this.data.loading) return;
    const userMsg = { role: 'user', content: text, time: fmt.formatTime(), structuredParams: requirement || null };
    this.setData({ messages: this.data.messages.concat([userMsg]), lastFailed: null });
    this.scrollToBottom();
    this.requestReply(text, requirement);
  },

  requestReply(text, requirement) {
    this.setData({ loading: true });
    this.scrollToBottom();
    // 表单产出的是 RequirementInput（fov_x_mm/min_defect_mm/wd_mm...），必须放在 requirement 字段，
    // structured_params 是另一套 StructuredRequirement 契约（mode/categories/...），混用会被后端静默丢弃。
    api.sendChat({
      conversation_id: this.data.conversationId || null,
      client_type: 'miniprogram',
      message: text,
      requirement: requirement || null
    }).then((res) => {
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
      if (convId) wx.setStorageSync('vk_conversation_id', convId);
      this.setData({ messages: this.data.messages.concat([reply]), conversationId: convId, loading: false });
      this.scrollToBottom();
    }).catch((err) => {
      const failed = {
        role: 'assistant',
        content: '请求失败：' + ((err && err.message) || '未知错误'),
        time: fmt.formatTime(),
        failed: true
      };
      this.setData({
        messages: this.data.messages.concat([failed]),
        loading: false,
        lastFailed: { text: text, structuredParams: requirement || null }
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
