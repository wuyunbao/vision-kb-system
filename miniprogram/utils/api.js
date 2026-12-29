// 统一请求封装：自动在 Mock 与真实后端之间切换，并预留 v1 接口清单
const mock = require('./mock');

const TIMEOUT = 30000;

function getAppSafe() {
  try {
    return getApp();
  } catch (err) {
    return { globalData: { useMock: true, apiBase: '', accessToken: '' } };
  }
}

function request(path, method, data) {
  const methodName = method || 'GET';
  const app = getAppSafe();
  const g = app.globalData || {};
  if (g.useMock) {
    return mock.handle(path, methodName, data);
  }
  const base = (g.apiBase || '').replace(/\/$/, '');
  const header = { 'Content-Type': 'application/json', 'X-Client-Type': 'miniprogram' };
  if (g.accessToken) {
    header.Authorization = 'Bearer ' + g.accessToken;
  }
  return new Promise((resolve, reject) => {
    wx.request({
      url: base + path,
      method: methodName,
      data: data === null || data === undefined ? undefined : data,
      header: header,
      timeout: TIMEOUT,
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
          return;
        }
        const body = res.data || {};
        const detail = typeof body.detail === 'string' ? body.detail : (body.message || ('HTTP ' + res.statusCode));
        const err = new Error(res.statusCode === 401 ? ('未登录或登录已过期：' + detail) : detail);
        err.statusCode = res.statusCode;
        reject(err);
      },
      fail(err) {
        reject(new Error((err && err.errMsg) || '网络异常，请检查 HTTPS 域名配置'));
      }
    });
  });
}

module.exports = {
  request,
  getSchema: () => request('/api/v1/vision/schema', 'GET'),
  sendChat: (payload) => request('/api/v1/vision/chat', 'POST', payload),
  listConversations: () => request('/api/v1/vision/conversations', 'GET'),
  getConversationDetail: (id) => request('/api/v1/vision/conversations/' + id, 'GET'),
  listSolutions: (category, keyword) =>
    request('/api/v1/vision/solutions?category=' + encodeURIComponent(category || '') + '&keyword=' + encodeURIComponent(keyword || ''), 'GET'),
  getSolutionDetail: (id) => request('/api/v1/vision/solutions/' + id, 'GET'),
  // 预留：兼容互斥校验接口（后端 /api/v1/vision/compatibility/check 落地后直接可用）
  checkCompatibility: (payload) => request('/api/v1/vision/compatibility/check', 'POST', payload)
};
