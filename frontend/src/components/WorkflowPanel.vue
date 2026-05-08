<template>
  <!-- 当前工作流信息（步骤0以外时显示主题方向） -->
  <div v-if="currentStep > 0 && topicDirection" class="current-workflow-info">
    <div class="workflow-info-item">
      <span class="workflow-info-label">主题方向：</span>
      <span class="workflow-info-value">{{ topicDirection }}</span>
    </div>
    <div v-if="selectedTopic" class="workflow-info-item">
      <span class="workflow-info-label">已选选题：</span>
      <span class="workflow-info-value">{{ selectedTopic }}</span>
    </div>
  </div>

  <!-- 步骤 0: 输入主题 -->
  <div v-if="currentStep === 0" class="card">
    <div class="card-title">输入主题方向</div>
    <div style="display: flex; gap: 12px;">
      <input
        :value="topicDirection"
        class="input"
        placeholder="请输入内容主题方向，例如：AI技术、Python开发、职场技能"
        @input="$emit('update:topicDirection', $event.target.value)"
        @keyup.enter="$emit('start')"
      />
      <button
        class="btn btn-primary"
        :disabled="!topicDirection.trim() || loading"
        @click="$emit('start')"
      >
        {{ loading ? '生成中...' : '开始' }}
      </button>
    </div>
  </div>

  <!-- 步骤 1: 选择选题 -->
  <div v-if="currentStep === 1" class="card">
    <div class="card-title">请选择一个选题</div>
    <!-- 流式生成中：显示实时内容 -->
    <div v-if="loading && streamingTopicsText" class="streaming-content">
      <div class="streaming-label">AI 正在生成选题...</div>
      <div class="streaming-text">
        {{ streamingTopicsText }}
        <span class="typing-cursor">▊</span>
      </div>
    </div>
    <!-- 加载中但还没有内容 -->
    <div v-else-if="loading && generatedTopics.length === 0 && !streamingTopicsText" class="loading">
      <div class="loading-spinner"></div>
      <p style="margin-top: 12px;">AI 正在生成选题...</p>
    </div>
    <!-- 已生成选题列表 -->
    <div v-else class="topic-list">
      <div
        v-for="(topic, index) in generatedTopics"
        :key="index"
        class="topic-item"
        :class="{ selected: selectedTopic === topic }"
        @click="$emit('update:selectedTopic', topic)"
      >
        {{ topic }}
      </div>
      <div v-if="loading && generatedTopics.length > 0" class="loading-small" style="margin-top: 12px;">
        <div class="loading-spinner-small"></div>
        <span style="margin-left: 8px; color: #666;">正在生成更多选题...</span>
      </div>
    </div>
    <div class="btn-group">
      <button
        class="btn btn-primary"
        :disabled="!selectedTopic || loading"
        @click="$emit('selectTopic')"
      >
        确认选题
      </button>
      <button class="btn" style="background: #f0f0f0;" @click="$emit('reset')">
        重新开始
      </button>
    </div>
  </div>

  <!-- 步骤 2: 审核文章 -->
  <div v-if="currentStep === 2" class="card">
    <div class="card-title">审核文章草稿</div>
    <div v-if="loading && !articleContent" class="loading">
      <div class="loading-spinner"></div>
      <p style="margin-top: 12px;">AI 正在撰写文章...</p>
    </div>
    <template v-else>
      <div class="article-content">
        {{ articleContent }}
        <span v-if="loading" class="typing-cursor">▊</span>
      </div>
      <div class="feedback-section">
        <label>驳回反馈（可选）:</label>
        <textarea
          :value="feedback"
          class="textarea"
          placeholder="如果需要驳回，请输入修改意见..."
          :disabled="loading"
          @input="$emit('update:feedback', $event.target.value)"
        ></textarea>
      </div>
      <div class="btn-group">
        <button
          class="btn btn-success"
          :disabled="loading"
          @click="$emit('approve')"
        >
          通过
        </button>
        <button
          class="btn btn-danger"
          :disabled="loading"
          @click="$emit('reject')"
        >
          驳回重写
        </button>
      </div>
    </template>
  </div>

  <!-- 步骤 3: 生成配图中 -->
  <div v-if="currentStep === 3" class="card">
    <div class="card-title">正在生成配图</div>

    <!-- 显示配图摘要（视觉要点） -->
    <div v-if="visualPoints.length > 0" class="visual-summary">
      <div class="visual-summary-title">配图摘要（AI 提取的视觉要点）</div>
      <ul class="visual-summary-list">
        <li v-for="(point, index) in visualPoints" :key="index">
          <span class="visual-point-index">{{ index + 1 }}</span>
          <span class="visual-point-text">{{ point }}</span>
        </li>
      </ul>
    </div>

    <div class="loading">
      <div class="loading-spinner"></div>
      <p style="margin-top: 12px;">AI 正在根据配图摘要生成图片...</p>
    </div>
  </div>

  <!-- 步骤 4: 完成 -->
  <div v-if="currentStep === 4">
    <div class="card">
      <div class="card-title">最终文章</div>
      <div class="article-content">{{ articleContent }}</div>
    </div>

    <div v-if="imageUrls.length > 0" class="card">
      <div class="card-title">生成的配图</div>
      <div class="image-grid">
        <div v-for="(url, index) in imageUrls" :key="index" class="image-item">
          <img :src="url" :alt="'配图 ' + (index + 1)" />
        </div>
      </div>
    </div>

    <div v-if="visualPoints.length > 0" class="card">
      <div class="card-title">视觉要点</div>
      <ul style="padding-left: 20px;">
        <li v-for="(point, index) in visualPoints" :key="index" style="margin-bottom: 8px;">
          {{ point }}
        </li>
      </ul>
    </div>

    <div class="btn-group">
      <button class="btn btn-primary" @click="$emit('reset')">
        开始新的创作
      </button>
    </div>
  </div>

  <!-- 节点执行指标面板 - 有数据就显示 -->
  <div v-if="nodeMetrics.length > 0" class="card">
    <div class="metrics-panel">
      <div class="metrics-panel-title">节点执行指标</div>

      <!-- 汇总统计 -->
      <div class="metrics-summary">
        <div class="metrics-summary-item">
          <div class="metrics-summary-value">{{ totalDuration }}</div>
          <div class="metrics-summary-label">总耗时</div>
        </div>
        <div class="metrics-summary-item">
          <div class="metrics-summary-value">{{ totalTokens.toLocaleString() }}</div>
          <div class="metrics-summary-label">总Token</div>
        </div>
        <div class="metrics-summary-item">
          <div class="metrics-summary-value">{{ nodeMetrics.length }}</div>
          <div class="metrics-summary-label">已执行节点</div>
        </div>
      </div>

      <!-- 各节点详情 -->
      <div class="metrics-list">
        <div v-for="(metric, index) in nodeMetrics" :key="index" class="metrics-item">
          <div class="metrics-node-name">{{ getNodeDisplayName(metric.node_name) }}</div>
          <div class="metrics-node-details">
            <div class="metrics-detail">
              <span class="metrics-detail-label">耗时:</span>
              <span class="metrics-detail-value highlight">{{ formatDuration(metric.duration_ms) }}</span>
            </div>
            <div class="metrics-detail">
              <span class="metrics-detail-label">输入:</span>
              <span class="metrics-detail-value">{{ metric.input_tokens || 0 }} tokens</span>
            </div>
            <div class="metrics-detail">
              <span class="metrics-detail-label">输出:</span>
              <span class="metrics-detail-value">{{ metric.output_tokens || 0 }} tokens</span>
            </div>
            <div class="metrics-detail">
              <span class="metrics-detail-label">总计:</span>
              <span class="metrics-detail-value highlight">{{ metric.total_tokens || 0 }} tokens</span>
            </div>
            <div v-if="metric.model" class="metrics-detail">
              <span class="metrics-detail-label">模型:</span>
              <span class="metrics-detail-value">{{ metric.model }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- 调试信息 -->
  <div v-if="threadId" class="card" style="margin-top: 20px; background: #fafafa;">
    <div class="card-title" style="font-size: 14px; color: #666;">工作流信息</div>
    <div style="font-size: 12px; color: #999;">
      <p>Thread ID: {{ threadId }}</p>
      <p>当前状态: {{ workflowStatus }}</p>
      <p v-if="interruptInfo">中断信息: {{ JSON.stringify(interruptInfo) }}</p>
    </div>
  </div>

  <!-- 流式日志面板 -->
  <div class="card stream-log-card">
    <div class="stream-log-header" @click="$emit('toggleStreamLog')">
      <div class="stream-log-title">
        <span class="stream-log-icon">📡</span>
        Graph 流式输出日志
        <span class="stream-log-badge" v-if="streamLogs.length > 0">{{ streamLogs.length }}</span>
      </div>
      <div class="stream-log-actions">
        <button
          class="stream-log-clear-btn"
          @click.stop="$emit('clearStreamLogs')"
          v-if="streamLogs.length > 0"
        >
          清空
        </button>
        <span class="stream-log-toggle">{{ streamLogOpen ? '▼' : '▶' }}</span>
      </div>
    </div>

    <div v-if="streamLogOpen" class="stream-log-content">
      <div v-if="streamLogs.length === 0" class="stream-log-empty">
        暂无日志，启动工作流后将显示流式输出数据
      </div>
      <div v-else class="stream-log-list" ref="streamLogList">
        <div
          v-for="(log, index) in streamLogs"
          :key="index"
          class="stream-log-item"
          :class="['log-type-' + log.type]"
        >
          <div class="log-header">
            <span class="log-time">{{ log.time }}</span>
            <span class="log-type-badge" :class="'badge-' + log.type">{{ log.type }}</span>
            <span class="log-source" v-if="log.source">{{ log.source }}</span>
          </div>
          <div class="log-content">
            <template v-if="log.type === 'llm_token'">
              <span class="log-token">{{ log.content }}</span>
            </template>
            <template v-else-if="log.data">
              <pre class="log-data">{{ formatLogData(log.data) }}</pre>
            </template>
            <template v-else>
              <span>{{ log.message }}</span>
            </template>
          </div>
        </div>
      </div>

      <!-- 日志统计 -->
      <div class="stream-log-stats" v-if="streamLogs.length > 0">
        <div class="stat-item">
          <span class="stat-label">总事件:</span>
          <span class="stat-value">{{ streamLogs.length }}</span>
        </div>
        <div class="stat-item">
          <span class="stat-label">Token数:</span>
          <span class="stat-value">{{ tokenCount }}</span>
        </div>
        <div class="stat-item">
          <span class="stat-label">节点更新:</span>
          <span class="stat-value">{{ updateCount }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  formatDuration,
  getNodeDisplayName
} from '../utils/formatters.js'

defineProps({
  // Workflow state
  currentStep: { type: Number, default: 0 },
  loading: { type: Boolean, default: false },
  threadId: { type: String, default: '' },
  workflowStatus: { type: String, default: '' },
  interruptInfo: { type: Object, default: null },
  topicDirection: { type: String, default: '' },
  generatedTopics: { type: Array, default: () => [] },
  selectedTopic: { type: String, default: '' },
  streamingTopicsText: { type: String, default: '' },
  articleContent: { type: String, default: '' },
  feedback: { type: String, default: '' },
  imageUrls: { type: Array, default: () => [] },
  visualPoints: { type: Array, default: () => [] },
  nodeMetrics: { type: Array, default: () => [] },
  totalDuration: { type: String, default: '0s' },
  totalTokens: { type: Number, default: 0 },
  // Stream log state
  streamLogOpen: { type: Boolean, default: false },
  streamLogs: { type: Array, default: () => [] },
  streamLogList: { type: Object, default: null },
  tokenCount: { type: Number, default: 0 },
  updateCount: { type: Number, default: 0 },
  // Formatter from composable
  formatLogData: { type: Function, required: true }
})

defineEmits([
  'start',
  'selectTopic',
  'approve',
  'reject',
  'reset',
  'update:topicDirection',
  'update:selectedTopic',
  'update:feedback',
  'toggleStreamLog',
  'clearStreamLogs'
])
</script>
