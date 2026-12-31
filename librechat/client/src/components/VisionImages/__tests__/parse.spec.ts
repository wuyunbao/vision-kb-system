import { parseVisionImages } from '../parse';

const name = 'search_vision_images_mcp_vision-kb';
const image = {
  asset_id: 'mal1', revision: 'sample', kind: 'dimension', quality: 'normal',
  parts: [1], shared: false, multiple_specs: false, illustrative: false,
};
const manifest = {
  version: 1, status: 'ok', parts: [{ intent: 'drawing', status: 'ok' }], images: [image],
};
const prefix = '图片检索 ok，检索成功。共 1 项图片引用，未读取图片。\nVISION_IMAGES:';
const output = prefix + JSON.stringify(manifest);

test('持久化身份与实时来源必须一致，后台任务必须正常完成', () => {
  const server = 'vision-kb';
  const ok = { mcpServerName: server, serverName: server, backgroundTask: { status: 'completed' } };
  expect(parseVisionImages(part(ok))).toEqual({ callId: 'call', manifest });
  expect(parseVisionImages(part(ok), 'other')).toBeNull();
  expect(parseVisionImages(part({ ...ok, name: 'search_vision_images' }))).toBeNull();
  for (const change of [
    { mcpServerName: 'other' }, { mcpServerName: server, serverName: 'other' },
    { mcpServerName: 'other', serverName: server }, { backgroundTask: { status: 'error' } },
    { backgroundTask: { status: 'completed', cancelled: true } }, { backgroundTask: {} },
    { approval: {} }, { progress: undefined },
  ]) {
    expect(parseVisionImages(part(change), server)).toBeNull();
  }
});

function part(change: Record<string, unknown> = {}) {
  return { type: 'tool_call', tool_call: { id: 'call', name, progress: 1, output, ...change } };
}

test('正式服务与工具身份', () => {
  const expected = { callId: 'call', manifest };
  expect(parseVisionImages(part())).toEqual(expected);
  const bare = part({ name: 'search_vision_images' });
  expect(parseVisionImages(bare)).toBeNull();
  expect(parseVisionImages(bare, 'vision-kb')).toEqual(expected);
  expect(parseVisionImages(part(), 'other')).toBeNull();
  for (const change of [
    { name: name + '-other' }, { serverName: 'other' }, { name: 'search_knowledge_graph_mcp_vision-kb' },
    { id: ' ' }, { type: 'text' }, { progress: 0.9 }, { runStepStatus: 'failed' },
    { inputValidationError: true }, { isError: true }, { outputTruncated: true },
  ]) {
    expect(parseVisionImages(part(change))).toBeNull();
  }
});

test('旧版、普通文本、截断及恢复', () => {
  expect(parseVisionImages(output)).toBeNull();
  expect(parseVisionImages({ ...part(), type: 'text' })).toBeNull();
  for (const text of ['旧版摘要', '```json\n' + output + '\n```', output.slice(0, -1),
    output + output, output.replace('"version":1', '"version":2,"version":1')]) {
    expect(parseVisionImages(part({ output: text }))).toBeNull();
  }
  expect(parseVisionImages(part({ runStepStatus: 'completed', outputTruncated: false })))
    .toEqual({ callId: 'call', manifest });
});

test('版本、类型、资源身份和分项约束', () => {
  for (const bad of [
    { version: 2 }, { status: 'clarify' }, { parts: [] }, { extra: true },
    { images: [image, image] }, { images: [] },
    ...[{ parts: [2] }, { parts: [1, 1] }, { parts: ['1'] }, { quality: 'bad' },
      { kind: 'case' }, { shared: 0 }, { revision: '../x' }, { asset_id: 'a/b' },
      { url: 'hidden' }].map((change) => ({ images: [{ ...image, ...change }] })),
  ]) {
    expect(parseVisionImages(part({ output: prefix + JSON.stringify({ ...manifest, ...bad }) }))).toBeNull();
  }
  const pair = { ...manifest, images: [image, { ...image, revision: 'V2' }] };
  const text = prefix.replace('共 1', '共 2') + JSON.stringify(pair);
  expect(parseVisionImages(part({ output: text }))?.manifest).toEqual(pair);
});
