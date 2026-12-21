const api = require('../../utils/api');

Page({
  data: {
    conversationId: null,
    messages: [],
    inputText: '',
    loading: false
  },
  onShow() {
    const app = getApp();
    if (app.globalData.pendingRequirement) {
      const req = app.globalData.pendingRequirement;
      app.globalData.pendingRequirement = null;
      this.sendMessage('请根据我提交的结构化需求进行参数核对、公式计算与 14 品牌硬件选型', req);
    }
  },
  onInput(e) { this.setData({ inputText: e.detail.value }); },
  onSend() {
    const text = (this.data.inputText || '').trim();
    if (!text || this.data.loading) return;
    this.setData({ inputText: '' });
    this.sendMessage(text, null);
  },
  sendMessage(text, structuredParams) {
    const next = [...this.data.messages, { role: 'user', content: text }];
    this.setData({ messages: next, loading: true });
    api.sendChat({
      conversation_id: this.data.conversationId,
      client_type: 'miniprogram',
      message: text,
      structured_params: structuredParams
    }).then((res) => {
      const d = (res && res.data) || {};
      this.setData({
        conversationId: d.conversation_id || this.data.conversationId,
        messages: [...this.data.messages, { role: 'assistant', content: d.reply_markdown || res.message || '暂无回复' }],
        loading: false
      });
    }).catch(() => {
      this.setData({
        messages: [...this.data.messages, { role: 'assistant', content: '请求失败，请检查服务端 HTTPS 域名配置。' }],
        loading: false
      });
    });
  }
});
