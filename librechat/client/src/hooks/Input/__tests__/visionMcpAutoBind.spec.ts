import { Constants, LocalStorageKeys } from 'librechat-data-provider';
import type { MCPServerStatus, TEphemeralAgent } from 'librechat-data-provider';
import {
  bindVision,
  canAutoBindVision,
  hasStoredSelection,
  initialVisionSelection,
} from '../visionMcpAutoBind';

const name = 'vision-kb';
const server = { serverName: name, config: { customUserVars: {} } };
const idle: MCPServerStatus = {
  requiresOAuth: false,
  requestScoped: true,
  connectionState: 'disconnected',
  authorizationState: 'not_required',
};
type Manager = NonNullable<Parameters<typeof canAutoBindVision>[0]>;

function tab(
  id: string,
  env?: string,
): (state: Manager, choice?: string[]) => TEphemeralAgent | null {
  let snapshot: ReturnType<typeof initialVisionSelection> | null = null;
  let agent: TEphemeralAgent | null = null;
  return (state: Manager, choice?: string[]): TEphemeralAgent | null => {
    snapshot = initialVisionSelection(snapshot, id, env);
    if (choice) {
      agent = { mcp: choice };
    }
    if (!snapshot.stored && ready(state)) {
      agent = bindVision(agent);
    }
    return agent;
  };
}

function manager(status: Partial<MCPServerStatus> = {}): Manager {
  return {
    selectableServers: [server],
    connectionStatus: { [name]: { ...idle, ...status } },
    mcpValues: [],
    isInitializing: () => false,
  };
}

function ready(value: Manager): boolean {
  return canAutoBindVision(value, true, true, true);
}

describe('vision-kb tab isolation', () => {
  const prefix = LocalStorageKeys.LAST_MCP_;
  const contexts = [['new'], ['new', '__defaults__'], ['history']];
  for (const [id, env] of contexts) {
    for (const scoped of [false, true]) {
      it(`isolates delayed discovery for ${env ?? id}, requestScoped=${scoped}`, () => {
        const key = prefix + (env ?? id);
        const original = localStorage.getItem(key);
        const online = scoped
          ? manager()
          : manager({ requestScoped: false, connectionState: 'connected' });
        const pending = { ...online, connectionStatus: undefined };
        try {
          for (const first of [0, 1]) {
            localStorage.removeItem(key);
            const tabs = [tab(id, env), tab(id, env)];
            expect(tabs[0](pending)).toBe(null);
            expect(tabs[1](pending)).toBe(null);
            const selected = tabs[first](online);
            expect(selected).toEqual({ mcp: [name] });
            localStorage.setItem(key, JSON.stringify(selected?.mcp));
            expect(tabs[1 - first](online)).toEqual(selected);
            expect(tabs[first](pending)).toBe(selected);
            expect(tabs[1 - first](online)).toEqual(selected);
          }
        } finally {
          if (original === null) {
            localStorage.removeItem(key);
          } else {
            localStorage.setItem(key, original);
          }
        }
      });
    }
  }

});

describe('vision-kb selection lifetime', () => {
  const prefix = LocalStorageKeys.LAST_MCP_;

  it('protects initial storage and subsequent local decisions independently', () => {
    const key = prefix + 'tab-case';
    try {
      for (const choice of [[], ['other'], [name]]) {
        localStorage.setItem(key, JSON.stringify(choice));
        const protectedTab = tab('tab-case');
        protectedTab(manager({ authorizationState: 'authorizing' }));
        localStorage.removeItem(key);
        expect(protectedTab(manager())).toBe(null);
        const fresh = tab('tab-case');
        const edited = tab('tab-case');
        fresh(manager({ authorizationState: 'authorizing' }));
        edited(manager({ authorizationState: 'authorizing' }), choice);
        localStorage.setItem(key, JSON.stringify(choice));
        expect(fresh(manager())).toEqual({ mcp: [name] });
        expect(edited(manager())).toEqual({ mcp: choice });
      }
    } finally {
      localStorage.removeItem(key);
    }
  });

  it('resamples only on entering a different conversation or effective storage environment', () => {
    const key = prefix + 'tab-env';
    try {
      localStorage.setItem(key, '[]');
      const start = initialVisionSelection(null, 'new', 'tab-env');
      expect(start.stored).toBe(true);
      localStorage.removeItem(key);
      expect(initialVisionSelection(start, 'new', 'tab-env')).toBe(start);
      const history = initialVisionSelection(start, 'tab-history');
      expect(initialVisionSelection(history, 'tab-history', 'tab-env')).toBe(history);
      expect(initialVisionSelection(history, 'new', 'tab-env').stored).toBe(false);
      expect(initialVisionSelection(start, 'new', 'tab-empty').stored).toBe(false);
    } finally {
      localStorage.removeItem(key);
    }
  });
});

describe('vision-kb automatic selection', () => {
  it('keeps the ordinary connected path and rejects ordinary idle servers', () => {
    expect(ready(manager({ requestScoped: false }))).toBe(false);
    expect(ready(manager({
      connectionState: 'connected', requestScoped: false, authorizationState: undefined,
    }))).toBe(true);
  });

  it('accepts request scope from either metadata source', () => {
    expect(ready(manager())).toBe(true);
    expect(ready(manager({ authorizationState: 'authorized' }))).toBe(true);
    expect(ready(manager({ authorizationState: undefined }))).toBe(false);
    expect(ready({
      ...manager({ requestScoped: undefined }),
      selectableServers: [{ ...server, requestScoped: true }],
    })).toBe(true);
  });

  it('blocks incomplete configuration even on a connected request-scoped server', () => {
    const selectableServers = [{ ...server, config: { customUserVars: { token: {} } } }];
    const connected = manager({ connectionState: 'connected' });
    expect(ready({ ...connected, selectableServers })).toBe(false);
    expect(ready({ ...manager({ configurationState: 'configured' }), selectableServers })).toBe(true);
    expect(ready(manager({ configurationState: 'needs_configuration' }))).toBe(false);
    expect(ready(manager({ connectionState: 'connected' }))).toBe(true);
  });

  it('rejects contradictory connection and authorization states', () => {
    for (const connectionState of ['connecting', 'error'] as const) {
      expect(ready(manager({ connectionState }))).toBe(false);
    }
    for (const authorizationState of ['authorizing', 'needs_authorization', 'error'] as const) {
      expect(ready(manager({ authorizationState }))).toBe(false);
      expect(ready(manager({ connectionState: 'connected', authorizationState }))).toBe(false);
    }
  });

  it('waits for status and initialization to settle', () => {
    expect(ready({ ...manager(), connectionStatus: undefined })).toBe(false);
    expect(ready({ ...manager(), isLoading: true })).toBe(false);
    expect(ready({ ...manager(), isInitializing: () => true })).toBe(false);
    expect(ready(manager())).toBe(true);
  });

  it('respects the endpoint, permission and selectable catalog', () => {
    expect(canAutoBindVision(undefined, true, true, true)).toBe(false);
    expect(canAutoBindVision(manager(), false, true, true)).toBe(false);
    expect(canAutoBindVision(manager(), true, false, true)).toBe(false);
    expect(canAutoBindVision(manager(), true, true, false)).toBe(false);
    for (const selectableServers of [
      [],
      [{ ...server, serverName: 'other' }],
      [{ ...server, consumeOnly: true }],
      [{ ...server, config: { chatMenu: false } }],
    ]) {
      expect(ready({ ...manager(), selectableServers })).toBe(false);
    }
  });

  it('protects both the mirror and live agent including spec and user opt-outs', () => {
    for (const mcp of [[name], ['other'], []]) {
      const agent = { mcp };
      expect(bindVision(agent)).toBe(agent);
      expect(ready({ ...manager(), mcpValues: mcp })).toBe(mcp.length === 0);
    }
  });

  it('keeps conversation choices independent across rerenders and cancellation', () => {
    const flags = { skills: true, artifacts: 'on', web_search: true };
    const sessions: Record<string, TEphemeralAgent | null> = { new: null, history: flags };
    for (const id of ['new', 'history', 'new']) {
      sessions[id] = bindVision(sessions[id]);
    }
    expect(sessions.new).toEqual({ mcp: [name] });
    expect(sessions.history).toEqual({ ...flags, mcp: [name] });
    const cleared = { ...sessions.new, mcp: [] };
    expect(bindVision(cleared)).toBe(cleared);
    expect(bindVision(sessions.history)).toBe(sessions.history);
  });

  it('distinguishes absent storage from an explicit empty environment choice', () => {
    const prefix = LocalStorageKeys.LAST_MCP_;
    const key = prefix + 'test-defaults';
    try {
      localStorage.setItem(key, '[]');
      expect(hasStoredSelection(Constants.NEW_CONVO, 'test-defaults')).toBe(true);
      expect(hasStoredSelection('test-history', 'test-defaults')).toBe(false);
    } finally {
      localStorage.removeItem(key);
    }
  });
});
