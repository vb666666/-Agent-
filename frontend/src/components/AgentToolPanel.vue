<template>
  <div class="agent-side-section agent-section-compact">
    <div class="agent-tool-title">可用能力</div>
    <div v-if="agentTools.length === 0" class="empty-state">暂无可用能力</div>
    <div v-else class="agent-capability-list">
      <div v-for="tool in agentTools" :key="tool.id" class="agent-capability-card">
        <div class="agent-capability-header">
          <div>
            <span class="agent-capability-name">{{ getToolDisplayName(tool) }}</span>
            <span class="agent-capability-source">{{ getToolSourceLabel(tool) }}</span>
          </div>
          <span class="agent-status-badge" :class="tool.is_enabled ? 'status-success' : 'status-disabled'">
            {{ tool.is_enabled ? '可用' : '停用' }}
          </span>
        </div>
        <p>{{ getToolDescription(tool) }}</p>
        <div class="agent-capability-meta">
          <span>{{ getRiskLabel(tool.risk_level) }}</span>
          <span>{{ tool.requires_approval ? '执行前确认' : '可自动执行' }}</span>
        </div>
      </div>
    </div>
  </div>
  <div class="agent-side-section agent-section-medium">
    <div class="agent-side-header">
      <div class="agent-tool-title">外部能力连接</div>
      <button class="agent-link-btn" :disabled="mcpLoading" @click="$emit('refreshMcpServer')">刷新</button>
    </div>
    <div v-if="mcpPresets.length" class="mcp-preset-list">
      <button
        v-for="preset in mcpPresets"
        :key="preset.id"
        type="button"
        class="mcp-preset-card"
        @click="$emit('applyMcpPreset', preset)"
      >
        <span class="mcp-preset-head">
          <strong>{{ preset.name }}</strong>
          <small>{{ preset.category }} · {{ getRiskLabel(preset.risk_level) }}</small>
        </span>
        <span class="mcp-preset-desc">{{ preset.description }}</span>
      </button>
    </div>
    <div class="mcp-form">
      <input v-model="mcpForm.name" class="input" placeholder="连接名称" :disabled="mcpLoading" />
      <select v-model="mcpForm.transport" class="input" :disabled="mcpLoading">
        <option value="stdio">本地命令连接</option>
        <option value="streamable_http">HTTP 连接</option>
        <option value="sse">SSE 连接</option>
      </select>
      <input
        v-if="mcpForm.transport === 'stdio'"
        v-model="mcpForm.command"
        class="input"
        placeholder="连接命令（高级）"
        :disabled="mcpLoading"
      />
      <input
        v-else
        v-model="mcpForm.url"
        class="input"
        placeholder="服务地址"
        :disabled="mcpLoading"
      />
      <input
        v-for="envKey in Object.keys(mcpForm.env || {})"
        :key="envKey"
        :value="mcpForm.env[envKey]"
        class="input"
        type="password"
        :placeholder="`${envKey}（只保存在本地连接配置）`"
        :disabled="mcpLoading"
        @input="$emit('updateMcpEnv', envKey, $event.target.value)"
      />
      <button class="btn btn-primary mcp-create-btn" :disabled="mcpLoading || !mcpForm.name.trim()" @click="$emit('createMcpServer')">
        添加连接
      </button>
    </div>
    <div v-if="mcpLoading && mcpServers.length === 0" class="loading-small">
      <div class="loading-spinner-small"></div>
    </div>
    <div v-else-if="mcpServers.length === 0" class="empty-state">暂无外部能力连接</div>
    <div v-else class="mcp-server-list">
      <button
        v-for="server in mcpServers"
        :key="server.id"
        class="mcp-server-item"
        :class="{ active: selectedMcpServerId === server.id }"
        @click="$emit('selectMcpServer', server.id)"
      >
        <div>
          <span class="mcp-server-name">{{ server.name }}</span>
          <span class="mcp-server-meta">{{ getMcpTransportLabel(server.transport) }} · {{ getMcpConnectionTarget(server) }}</span>
        </div>
        <span class="agent-status-badge" :class="`status-${server.status}`">{{ getConnectionStatusLabel(server.status) }}</span>
      </button>
    </div>
    <div v-if="selectedMcpServerId" class="mcp-tool-panel">
      <div class="agent-side-header">
        <div class="agent-tool-title">已发现能力</div>
        <button class="agent-link-btn" :disabled="mcpLoading" @click="$emit('refreshMcpServer', selectedMcpServerId)">刷新能力</button>
      </div>
      <div v-if="mcpTools.length === 0" class="agent-empty-inline">暂无连接能力</div>
      <div v-else class="mcp-tool-list">
        <div v-for="tool in mcpTools" :key="tool.id" class="mcp-tool-item">
          <div class="mcp-tool-main">
            <div>
              <span class="mcp-tool-name">{{ tool.name }}</span>
              <span class="mcp-tool-description">{{ getMcpToolDescription(tool) }}</span>
            </div>
            <span class="agent-status-badge" :class="tool.is_enabled ? 'status-success' : ''">
              {{ tool.is_enabled ? '已启用' : '未启用' }}
            </span>
          </div>
          <div class="mcp-tool-meta">
            <span>{{ getRiskLabel(tool.risk_level) }}</span>
            <span>{{ tool.requires_approval ? '需确认' : '自动执行' }}</span>
          </div>
          <div class="mcp-tool-actions">
            <button class="agent-link-btn" :disabled="mcpLoading" @click="$emit('toggleMcpTool', tool)">
              {{ tool.is_enabled ? '禁用' : '启用' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  getToolDisplayName,
  getToolDescription,
  getToolSourceLabel,
  getMcpTransportLabel,
  getMcpConnectionTarget,
  getMcpToolDescription,
  getRiskLabel,
  getConnectionStatusLabel
} from '../utils/formatters.js'

defineProps({
  agentTools: { type: Array, default: () => [] },
  mcpPresets: { type: Array, default: () => [] },
  mcpLoading: { type: Boolean, default: false },
  mcpServers: { type: Array, default: () => [] },
  mcpTools: { type: Array, default: () => [] },
  selectedMcpServerId: { type: [String, Number, null], default: null },
  mcpForm: { type: Object, default: () => ({ name: '', transport: 'stdio', command: '', url: '', env: {} }) }
})

defineEmits([
  'applyMcpPreset',
  'selectMcpServer',
  'createMcpServer',
  'refreshMcpServer',
  'toggleMcpTool',
  'updateMcpEnv',
  'update:mcpForm'
])
</script>
