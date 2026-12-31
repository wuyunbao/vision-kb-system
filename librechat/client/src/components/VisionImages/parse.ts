/** 仅接受聊天系统交付的工具完成分项。引用不授予读取权限。 */
type Status = 'ok' | 'partial' | 'clarify' | 'no_match' | 'error';
type Intent = 'drawing' | 'manual' | 'case' | 'knowledge';
type Kind = 'dimension' | 'manual' | 'installation' | 'wiring' | 'optical' | 'case' | 'other';

export type ImageReference = {
  asset_id: string;
  revision: string;
  kind: Kind;
  quality: 'normal' | 'unknown' | 'low';
  parts: number[];
  shared: boolean;
  multiple_specs: boolean;
  illustrative: boolean;
};

export type ImageManifest = {
  version: 1;
  status: Status;
  parts: { intent: Intent; status: Status }[];
  images: ImageReference[];
};

const tool = 'search_vision_images';
const server = 'vision-kb';
const marker = '\nVISION_IMAGES:';
const statuses = new Set(['ok', 'partial', 'clarify', 'no_match', 'error']);
const kinds: Record<Intent, string[]> = {
  drawing: ['dimension'],
  manual: ['manual', 'installation', 'wiring', 'optical', 'other'],
  case: ['case'],
  knowledge: [],
};

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function shape(value: unknown, keys: string): value is Record<string, unknown> {
  const expected = keys.split(' ');
  return record(value) && Object.keys(value).length === expected.length &&
    expected.every((key) => Object.prototype.hasOwnProperty.call(value, key));
}

function validParts(value: unknown, status: string): value is ImageManifest['parts'] {
  if (!Array.isArray(value) || value.length > 4) {
    return false;
  }
  if (!value.length) {
    return status === 'error' || status === 'clarify';
  }
  const states = new Set<string>();
  for (const part of value) {
    if (!shape(part, 'intent status') || typeof part.intent !== 'string' ||
        !Object.prototype.hasOwnProperty.call(kinds, part.intent) ||
        typeof part.status !== 'string' || !statuses.has(part.status)) {
      return false;
    }
    states.add(part.status);
  }
  if (states.has('ok') || states.has('partial')) {
    return status === (states.size === 1 && states.has('ok') ? 'ok' : 'partial');
  }
  return !states.has('error') && status === (states.has('clarify') ? 'clarify' : 'no_match');
}

function validImage(value: unknown, parts: ImageManifest['parts']): value is ImageReference {
  if (!shape(value, 'asset_id illustrative kind multiple_specs parts quality revision shared') ||
      typeof value.asset_id !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(value.asset_id) ||
      typeof value.revision !== 'string' || !/^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$/.test(value.revision) ||
      typeof value.quality !== 'string' || !['normal', 'unknown', 'low'].includes(value.quality) ||
      typeof value.shared !== 'boolean' || typeof value.multiple_specs !== 'boolean' ||
      typeof value.illustrative !== 'boolean' || !Array.isArray(value.parts) ||
      !value.parts.length || value.parts.length > parts.length) {
    return false;
  }
  let last = 0;
  for (const n of value.parts) {
    if (!Number.isInteger(n) || n <= last || n > parts.length) {
      return false;
    }
    const part = parts[n - 1];
    if (!['ok', 'partial'].includes(part.status) || typeof value.kind !== 'string' ||
        !kinds[part.intent].includes(value.kind)) {
      return false;
    }
    last = n;
  }
  return true;
}

function validManifest(value: unknown): value is ImageManifest {
  if (!shape(value, 'images parts status version') || value.version !== 1 ||
      typeof value.status !== 'string' || !validParts(value.parts, value.status) ||
      !Array.isArray(value.images)) {
    return false;
  }
  const keys = new Set<string>();
  for (const image of value.images) {
    if (!validImage(image, value.parts)) {
      return false;
    }
    const key = image.asset_id + ':' + image.revision;
    if (keys.has(key)) {
      return false;
    }
    keys.add(key);
  }
  return true;
}

/** 裸工具名只有调用端另行提供可信服务归属时才能使用。 */
export function parseVisionImages(
  part: unknown,
  trustedServer?: string,
): { callId: string; manifest: ImageManifest } | null {
  if (!record(part) || part.type !== 'tool_call' || !record(part.tool_call)) {
    return null;
  }
  const call = part.tool_call;
  const task = call.backgroundTask;
  if (task !== undefined && (!record(task) || task.status !== 'completed' ||
      (task.cancelled !== undefined && task.cancelled !== false))) {
    return null;
  }
  if ((trustedServer !== undefined && trustedServer !== server) ||
      (call.name !== tool + '_mcp_' + server && !(call.name === tool && trustedServer === server)) ||
      (call.serverName !== undefined && call.serverName !== server) ||
      (call.mcpServerName !== undefined && call.mcpServerName !== server) ||
      (call.type !== undefined && call.type !== 'tool_call') ||
      typeof call.id !== 'string' || !call.id.trim() || call.progress !== 1 ||
      (call.runStepStatus !== undefined && call.runStepStatus !== 'completed') ||
      (call.outputTruncated !== undefined && call.outputTruncated !== false) ||
      call.inputValidationError || call.isError || call.approval != null ||
      typeof call.output !== 'string' || call.output.length > 262144) {
    return null;
  }
  const chunks = call.output.split(marker);
  if (chunks.length !== 2 || !chunks[0].startsWith('图片检索 ') || chunks[0].includes('```')) {
    return null;
  }
  try {
    const value: unknown = JSON.parse(chunks[1]);
    // v1 只接收 Python 生成的紧凑 JSON，拒绝重复键或附加内容。
    if (validManifest(value) && JSON.stringify(value) === chunks[1] &&
        chunks[0].startsWith('图片检索 ' + value.status + '，') &&
        chunks[0].split('\n')[0].endsWith('。共 ' + value.images.length + ' 项图片引用，未读取图片。')) {
      return { callId: call.id, manifest: value };
    }
  } catch {
    return null;
  }
  return null;
}
