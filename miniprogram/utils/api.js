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
        Authorization: app.globalData.accessToken ? 'Bearer ' + app.globalData.accessToken : ''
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
  listConversations: () => request('/api/v1/vision/conversations', 'GET'),
  listSolutions: (category = '', keyword = '', before = null) =>
    request(`/api/v1/vision/solutions?mine=true&category=${encodeURIComponent(category)}&keyword=${encodeURIComponent(keyword)}${before ? '&before_id=' + encodeURIComponent(before) : ''}`, 'GET'),
  getSolutionDetail: (id) => request(`/api/v1/vision/solutions/${id}`, 'GET')
};
