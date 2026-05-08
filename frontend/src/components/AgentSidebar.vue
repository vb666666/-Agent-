<template>
  <div class="agent-flow-nav" aria-label="Agent 会话与管理">
    <div class="agent-flow-nav-title">会话</div>
    <button class="agent-new-chat-btn" type="button" :disabled="agentRunsLoading" @click="$emit('newThread')">
      新任务
    </button>
    <div class="agent-sidebar-history">
      <div class="agent-side-header">
        <div class="agent-tool-title">最近任务</div>
        <button class="agent-link-btn" :disabled="agentRunsLoading" @click="$emit('refreshRuns')">刷新</button>
      </div>
      <div v-if="agentRunsLoading" class="loading-small">
        <div class="loading-spinner-small"></div>
      </div>
      <div v-else-if="agentRuns.length === 0" class="empty-state">暂无任务记录</div>
      <div v-else class="agent-run-list">
        <button
          v-for="run in agentRuns"
          :key="run.id"
          class="agent-run-item"
          :class="{ active: agentRun?.id === run.id }"
          @click="$emit('selectRun', run.id)"
        >
          <span class="agent-run-title">{{ run.input_text }}</span>
          <span class="agent-run-meta">
            <span class="agent-status-badge" :class="`status-${run.status}`">{{ getRunStatusLabel(run.status) }}</span>
            <span>{{ formatEventTime(run.created_at) }}</span>
          </span>
        </button>
      </div>
    </div>
    <div class="agent-sidebar-management">
      <div class="agent-flow-nav-title">管理</div>
      <button
        v-for="section in agentManagementSections"
        :key="section.value"
        class="agent-management-tab"
        :class="{ active: activeAgentSection === section.value }"
        type="button"
        @click="$emit('selectSection', section.value)"
      >
        <span>{{ section.label }}</span>
        <em v-if="section.count !== null">{{ section.count }}</em>
      </button>
    </div>
  </div>
</template>

<script setup>
import {
  getRunStatusLabel,
  formatEventTime
} from '../utils/formatters.js'

defineProps({
  agentRuns: { type: Array, default: () => [] },
  agentRunsLoading: { type: Boolean, default: false },
  agentRun: { type: Object, default: null },
  activeAgentSection: { type: String, default: 'run' },
  agentManagementSections: { type: Array, default: () => [] }
})

defineEmits([
  'newThread',
  'selectRun',
  'selectSection',
  'refreshRuns'
])
</script>
