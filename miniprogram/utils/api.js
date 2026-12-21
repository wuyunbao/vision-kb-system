function request(path, method = 'GET', data = null) {
  const app = getApp();
  const base = (app.globalData.apiBase || '').replace(/\/$/, '');
  return new Promise((resolve, reject) => {
    wx.request({
      url: `${base}${path}`,
      method,
      data,
      header: {
        'Content-Type': 'application/json',
        'X-Client-Type': 'miniprogram',
        'X-User-Id': app.globalData.userEmail || '',
        'X-User-Role': app.globalData.userRole || 'USER'
      },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
        } else {
          reject(new Error(`HTTP ${res.statusCode}`));
        }
      },
      fail(err) {
        reject(err);
      }
    });
  });
}

module.exports = {
  getSchema: () => request('/api/v1/vision/schema', 'GET'),
  sendChat: (payload) => request('/api/v1/vision/chat', 'POST', payload),
  listConversations: (userId) => request(`/api/v1/vision/conversations?user_id=${encodeURIComponent(userId || '')}`, 'GET'),
  listSolutions: (category = '', keyword = '') =>
    request(`/api/v1/vision/solutions?category=${encodeURIComponent(category)}&keyword=${encodeURIComponent(keyword)}`, 'GET'),
  getSolutionDetail: (id) => request(`/api/v1/vision/solutions/${id}`, 'GET')
};
