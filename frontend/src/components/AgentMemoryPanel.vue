<template>
  <!-- 待确认经验 -->
  <div class="agent-side-section agent-section-wide">
    <div class="agent-side-header">
      <div class="agent-tool-title">待确认经验</div>
      <button class="agent-link-btn" :disabled="memoryLoading" @click="$emit('refresh')">刷新</button>
    </div>
    <div class="memory-filter-tabs" role="group" aria-label="待确认经验范围筛选">
      <button
        v-for="filter in memoryScopeFilters"
        :key="filter.value"
        class="memory-filter-btn"
        :class="{ active: memoryScopeFilter === filter.value }"
        type="button"
        :aria-pressed="memoryScopeFilter === filter.value"
        @click="$emit('update:memoryScopeFilter', filter.value)"
      >
        <span>{{ filter.label }}</span>
        <strong>{{ memoryCandidateScopeCounts[filter.value] || 0 }}</strong>
      </button>
    </div>
    <div v-if="memoryLoading" class="loading-small">
      <div class="loading-spinner-small"></div>
    </div>
    <div v-else-if="filteredMemoryCandidates.length === 0" class="agent-empty-inline">暂无待确认经验</div>
    <div v-else class="memory-candidate-list">
      <div v-for="group in groupedMemoryCandidates" :key="group.key" class="memory-scope-group">
        <div class="memory-scope-header">
          <span class="memory-scope-label">{{ group.label }}</span>
          <span class="memory-scope-count">{{ group.items.length }}</span>
        </div>
        <div v-for="memory in group.items" :key="memory.id" class="memory-candidate-item">
          <div class="memory-card-header">
            <div>
              <div class="memory-card-title">{{ getMemoryTypeLabel(memory.memory_type) }}</div>
              <div class="memory-card-subtitle">{{ getMemorySourceLabel(memory.source_ref) }} · {{ getMemoryScopeLabel(memory.scope) }}</div>
            </div>
            <span class="memory-confidence-badge" :class="`level-${getMemoryConfidenceLevel(memory.confidence)}`">
              {{ getMemoryConfidenceText(memory.confidence) }}
            </span>
          </div>
          <div class="memory-review-hint">
            <span>判断建议</span>
            <strong>{{ getMemoryReviewHint(memory) }}</strong>
          </div>
          <div class="memory-candidate-content">{{ getMemorySummary(memory) }}</div>
          <details class="memory-detail">
            <summary>查看完整依据</summary>
            <p>{{ memory.content }}</p>
          </details>
          <div class="memory-candidate-actions">
            <button class="agent-link-btn" :disabled="memoryLoading" @click="$emit('approveMemory', memory.id)">采纳</button>
            <button class="agent-link-btn" :disabled="memoryLoading" @click="$emit('rejectMemory', memory.id)">忽略</button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- 已生效经验 -->
  <div class="agent-side-section agent-section-wide">
    <div class="agent-side-header">
      <div class="agent-tool-title">已生效经验</div>
      <button class="agent-link-btn" :disabled="memoryLoading" @click="$emit('refresh')">刷新</button>
    </div>
    <div class="memory-filter-tabs" role="group" aria-label="已生效经验范围筛选">
      <button
        v-for="filter in memoryScopeFilters"
        :key="filter.value"
        class="memory-filter-btn"
        :class="{ active: approvedMemoryScopeFilter === filter.value }"
        type="button"
        :aria-pressed="approvedMemoryScopeFilter === filter.value"
        @click="$emit('update:approvedMemoryScopeFilter', filter.value)"
      >
        <span>{{ filter.label }}</span>
        <strong>{{ approvedMemoryScopeCounts[filter.value] || 0 }}</strong>
      </button>
    </div>
    <div v-if="memoryLoading" class="loading-small">
      <div class="loading-spinner-small"></div>
    </div>
    <div v-else-if="filteredApprovedMemories.length === 0" class="agent-empty-inline">暂无已生效经验</div>
    <div v-else class="memory-candidate-list">
      <div v-for="group in groupedApprovedMemories" :key="group.key" class="memory-scope-group memory-approved-group">
        <div class="memory-scope-header">
          <span class="memory-scope-label">{{ group.label }}</span>
          <span class="memory-scope-count">{{ group.items.length }}</span>
        </div>
        <div v-for="memory in group.items" :key="memory.id" class="memory-candidate-item memory-approved-item">
          <div class="memory-card-header">
            <div>
              <div class="memory-card-title">{{ getMemoryTypeLabel(memory.memory_type) }}</div>
              <div class="memory-card-subtitle">{{ getMemorySourceLabel(memory.source_ref) }} · {{ getMemoryScopeLabel(memory.scope) }}</div>
            </div>
            <span class="memory-confidence-badge" :class="`level-${getMemoryConfidenceLevel(memory.confidence)}`">
              {{ getMemoryConfidenceText(memory.confidence) }}
            </span>
          </div>
          <div class="memory-candidate-content">{{ getMemorySummary(memory) }}</div>
          <details class="memory-detail">
            <summary>查看完整依据</summary>
            <p>{{ memory.content }}</p>
          </details>
          <div class="memory-candidate-actions">
            <button class="agent-link-btn" :disabled="memoryLoading" @click="$emit('expireMemory', memory.id)">停用</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  getMemoryTypeLabel,
  getMemorySourceLabel,
  getMemoryConfidenceLevel,
  getMemoryConfidenceText,
  getMemorySummary,
  getMemoryReviewHint,
  getMemoryScopeLabel
} from '../utils/formatters.js'

defineProps({
  memoryLoading: { type: Boolean, default: false },
  memoryCandidates: { type: Array, default: () => [] },
  approvedMemories: { type: Array, default: () => [] },
  memoryScopeFilter: { type: String, default: 'all' },
  approvedMemoryScopeFilter: { type: String, default: 'all' },
  memoryScopeFilters: { type: Array, default: () => [] },
  filteredMemoryCandidates: { type: Array, default: () => [] },
  filteredApprovedMemories: { type: Array, default: () => [] },
  groupedMemoryCandidates: { type: Array, default: () => [] },
  groupedApprovedMemories: { type: Array, default: () => [] },
  memoryCandidateScopeCounts: { type: Object, default: () => ({}) },
  approvedMemoryScopeCounts: { type: Object, default: () => ({}) }
})

defineEmits([
  'update:memoryScopeFilter',
  'update:approvedMemoryScopeFilter',
  'approveMemory',
  'rejectMemory',
  'expireMemory',
  'refresh'
])
</script>
