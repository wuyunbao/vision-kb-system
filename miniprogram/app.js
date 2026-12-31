// 全局配置与登录态：useMock=true 时所有请求走 utils/mock.js，便于无后端联调
App({
  globalData: {
    // 生产上线替换为客户已备案 HTTPS 域名（如 https://vision.example.com）
    apiBase: 'http://localhost:8000',
    useMock: false,
    authBase: 'http://localhost:3080',
    selectedCategory: '',
    accessToken: '',
    userEmail: '',
    userRole: 'USER',
    pendingRequirement: null,
    pendingSolutionId: null
  },

  onLaunch() {
    const token = wx.getStorageSync('vk_token') || '';
    const user = wx.getStorageSync('vk_user') || {};
    const mockFlag = wx.getStorageSync('vk_use_mock');
    this.globalData.accessToken = token;
    this.globalData.userEmail = user.email || '';
    this.globalData.userRole = user.role || 'USER';
    if (typeof mockFlag === 'boolean') {
      this.globalData.useMock = mockFlag;
    }
  },

  // 预留：对接企业登录态后写入 token 与角色（USER / ADMIN）
  setSession(token, user, role) {
    if (typeof user === 'string') user = { email: user, role };
    this.setMock(false);
    this.globalData.accessToken = token || '';
    this.globalData.userEmail = (user && user.email) || '';
    this.globalData.userRole = (user && user.role) || 'USER';
    wx.setStorageSync('vk_token', this.globalData.accessToken);
    wx.setStorageSync('vk_user', { email: this.globalData.userEmail, role: this.globalData.userRole });
  },

  clearSession() {
    this.globalData.accessToken = '';
    this.globalData.userEmail = '';
    this.globalData.userRole = 'USER';
    wx.removeStorageSync('vk_token');
    wx.removeStorageSync('vk_user');
  },

  // 联调开关：true=Mock 数据，false=真实 /api/v1/vision/*
  setMock(enabled) {
    if (this.globalData.useMock !== !!enabled) {
      this.globalData.pendingRequirement = null;
      this.globalData.pendingSolutionId = null;
      this.globalData.selectedCategory = '';
    }
    this.globalData.useMock = !!enabled;
    wx.setStorageSync('vk_use_mock', !!enabled);
  }
});
