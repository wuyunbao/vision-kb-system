const api = require('../../utils/api');

Page({
  data: { username: '', password: '', loading: false, errorMsg: '' },
  onUsername(e) { this.setData({ username: e.detail.value, errorMsg: '' }); },
  onPassword(e) { this.setData({ password: e.detail.value, errorMsg: '' }); },
  async onSubmit() {
    const raw = this.data.username.trim();
    const password = this.data.password;
    if (!raw || !password) {
      this.setData({ errorMsg: '请输入用户名和密码' });
      return;
    }
    const canonicalEmail = raw.includes('@') ? raw : `${raw.toLowerCase()}@visionkb.local`;
    this.setData({ loading: true, errorMsg: '' });
    try {
      const res = await api.login(canonicalEmail, password);
      const token = res.token || '';
      const role = (res.user && res.user.role) || 'USER';
      if (!token) throw new Error('登录未返回有效凭证');
      getApp().setSession(token, raw.replace(/@visionkb\.local$/i, ''), role);
      wx.showToast({ title: '登录成功', icon: 'success' });
      wx.switchTab({ url: '/pages/chat/chat' });
    } catch (err) {
      this.setData({ errorMsg: err.message || '登录失败，请检查用户名或密码' });
    } finally {
      this.setData({ loading: false });
    }
  }
});
