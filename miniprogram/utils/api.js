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

function request(path, method, data, login = false) {
  const methodName = method || 'GET';
  const app = getAppSafe();
  const g = app.globalData || {};
  if (g.useMock && !login) {
    return mock.handle(path, methodName, data);
  }
  const base = ((login ? g.authBase : g.apiBase) || '').replace(/\/$/, '');
  const header = { 'Content-Type': 'application/json', 'X-Client-Type': 'miniprogram' };
  const owner = g.accessToken;
  if (owner && !login) {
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
        if (!login && (owner !== g.accessToken || g.useMock)) return reject(new Error('账号或模式已变更'));
        if (res.statusCode === 401 && owner && !login) {
          app.clearSession();
          wx.navigateTo({ url: '/pages/login/login' });
        }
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
  login: (email, password) => request('/api/auth/login', 'POST', {email, password}, true),
  evaluateFeasibility: (req) => request('/api/v1/vision/evaluate-feasibility', 'POST', req),
  validateAndCalc: (formulaId, params) => request('/api/v1/vision/validate-and-calc', 'POST', {formula_id:formulaId, params}),
  getSchema: () => request('/api/v1/vision/schema', 'GET'),
  sendChat: (payload) => request('/api/v1/vision/chat', 'POST', payload),
  listConversations: () => request('/api/v1/vision/conversations', 'GET'),
  getConversationDetail: (id) => request('/api/v1/vision/conversations/' + id, 'GET'),
  listSolutions: (category, keyword, beforeId) =>
    request('/api/v1/vision/solutions?category=' + encodeURIComponent(category || '') + '&keyword=' + encodeURIComponent(keyword || '') + '&mine=true&limit=20' + (beforeId ? '&before_id=' + encodeURIComponent(beforeId) : ''), 'GET'),
  getSolutionDetail: (id) => request('/api/v1/vision/solutions/' + id, 'GET'),
  // 预留：兼容互斥校验接口（后端 /api/v1/vision/compatibility/check 落地后直接可用）
  checkCompatibility: (payload) => request('/api/v1/vision/compatibility/check', 'POST', payload)
};
