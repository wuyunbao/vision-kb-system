// 使用微信页面的真实处理函数，网络调用仅使用合成数据。
const test = require('node:test');
const assert = require('node:assert/strict');
const app = { globalData: { accessToken: 'session-a', apiBase: 'https://trial.invalid' } };
const requests = [];
let page;
global.getApp = () => app;
global.wx = { request: (args) => requests.push(args) };
global.Page = (definition) => {
  page = { ...definition, setData(patch) { Object.assign(this.data, patch); } };
};
require('../miniprogram/pages/solution/solution.js');
const respond = (req, data) => req.success({ statusCode: 200, data: { code: 0, data } });
const tick = () => new Promise((resolve) => setImmediate(resolve));

test('refresh, load older results and discard stale responses after an account switch', async () => {
  page.onShow();
  const first = requests.shift();
  assert.match(first.url, /mine=true/);
  assert.equal(first.header.Authorization, 'Bearer session-a');
  respond(first, { items: [{ id: 6 }], has_more: true });
  await tick();
  const loading = page.loadMore();
  const older = requests.shift();
  assert.match(older.url, /before_id=6/);
  respond(older, { items: [{ id: 3 }], has_more: false });
  await loading;
  assert.deepEqual(page.data.items.map((x) => x.id), [6, 3]);
  const select = page.onSelect({ currentTarget: { dataset: { id: 3 } } });
  const stale = requests.shift();
  page.onHide();
  app.globalData.accessToken = 'session-b';
  page.onShow();
  respond(requests.shift(), { items: [], has_more: false });
  respond(stale, { solution: { title: 'old private' } });
  await select;
  assert.equal(page.data.detail, null);
  assert.deepEqual(page.data.items, []);
  app.globalData.accessToken = '';
  page.onShow();
  assert.equal(requests.length, 0);
  assert.match(page.data.error, /登录/);
});
