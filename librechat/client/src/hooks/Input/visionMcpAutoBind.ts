import { Constants, LocalStorageKeys } from 'librechat-data-provider';
import type { MCPServerStatus, TEphemeralAgent } from 'librechat-data-provider';
import { isMCPServerReadyForAgent } from '~/components/MCP/mcpServerUtils';

const serverName = 'vision-kb';

type Selection = {
  selectableServers: {
    serverName: string;
    requestScoped?: boolean;
    consumeOnly?: boolean;
    config: { chatMenu?: boolean; customUserVars?: Record<string, unknown> };
  }[];
  connectionStatus?: Record<string, MCPServerStatus>;
  isInitializing: (name: string) => boolean;
  isLoading?: boolean;
  mcpValues: string[];
};

export function canAutoBindVision(
  manager: Selection | undefined,
  enabled: boolean,
  toolsEnabled: boolean,
  canUseMcp: boolean,
): boolean {
  if (!enabled || !toolsEnabled || !canUseMcp || !manager) {
    return false;
  }
  if (manager.isLoading || manager.mcpValues?.length) {
    return false;
  }
  const server = manager.selectableServers?.find((s) => s.serverName === serverName);
  const status = manager.connectionStatus?.[serverName];
  if (!server || server.consumeOnly || server.config.chatMenu === false || !status) {
    return false;
  }
  const { connectionState, authorizationState, configurationState } = status;
  if (
    manager.isInitializing(serverName) ||
    (connectionState !== 'connected' && connectionState !== 'disconnected') ||
    configurationState === 'needs_configuration' ||
    (authorizationState !== undefined &&
      authorizationState !== 'authorized' &&
      authorizationState !== 'not_required')
  ) {
    return false;
  }
  return isMCPServerReadyForAgent(
    status,
    status.requestScoped === true || server.requestScoped === true,
    Object.keys(server.config.customUserVars ?? {}).length > 0,
  );
}

function storageSuffix(conversationId: string, storageContextKey?: string): string {
  return conversationId === Constants.NEW_CONVO && storageContextKey ? storageContextKey : conversationId;
}

// The mirror defaults to [] even before hydration. An explicitly stored [] is a choice.
export function hasStoredSelection(conversationId: string, storageContextKey?: string): boolean {
  const suffix = storageSuffix(conversationId, storageContextKey);
  try {
    const raw = localStorage.getItem(`${LocalStorageKeys.LAST_MCP_}${suffix}`);
    return raw !== null && Array.isArray(JSON.parse(raw));
  } catch {
    return true;
  }
}

type InitialSelection = { conversationId: string; suffix: string; stored: boolean };

export function initialVisionSelection(
  previous: InitialSelection | null,
  conversationId: string,
  storageContextKey?: string,
): InitialSelection {
  const suffix = storageSuffix(conversationId, storageContextKey);
  if (previous?.conversationId === conversationId && previous.suffix === suffix) {
    return previous;
  }
  return { conversationId, suffix, stored: hasStoredSelection(conversationId, storageContextKey) };
}

// Read the latest selection inside the updater, including an explicit spec or user opt-out.
export function bindVision(agent: TEphemeralAgent | null): TEphemeralAgent | null {
  return agent?.mcp === undefined ? { ...agent, mcp: [serverName] } : agent;
}
