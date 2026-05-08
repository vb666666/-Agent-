<template>
  <div class="agent-side-section agent-section-full">
    <div class="agent-side-header">
      <div class="agent-tool-title">运营反馈</div>
      <button class="agent-link-btn" :disabled="opsLoading" @click="$emit('refresh')">刷新</button>
    </div>
    <div class="ops-workflow-grid">
      <div class="ops-step-card">
        <div class="ops-step-heading">
          <span>1</span>
          <div>
            <strong>新建运营活动</strong>
            <p>用于把同一批内容、目标和后续反馈归到一起。</p>
          </div>
        </div>
        <div class="ops-form">
          <input v-model="campaignForm.name" class="input" placeholder="运营活动名称" :disabled="opsLoading" />
          <input v-model="campaignForm.objective" class="input" placeholder="目标，如：获客/转化/品牌" :disabled="opsLoading" />
          <button class="btn btn-primary mcp-create-btn" :disabled="opsLoading || !campaignForm.name.trim()" @click="$emit('createCampaign')">
            新建活动
          </button>
        </div>
      </div>
      <div class="ops-step-card">
        <div class="ops-step-heading">
          <span>2</span>
          <div>
            <strong>记录发布内容</strong>
            <p>内容记录会和任务、活动、后续指标关联。</p>
          </div>
        </div>
        <div class="ops-form">
          <input v-model="contentForm.title" class="input" placeholder="内容标题" :disabled="opsLoading" />
          <input v-model="contentForm.platform" class="input" placeholder="平台，如：xiaohongshu" :disabled="opsLoading" />
          <button class="btn btn-primary mcp-create-btn" :disabled="opsLoading || !contentForm.title.trim()" @click="$emit('createContentPiece')">
            记录内容
          </button>
        </div>
      </div>
      <div class="ops-step-card ops-step-card-wide">
        <div class="ops-step-heading">
          <span>3</span>
          <div>
            <strong>写入真实指标</strong>
            <p>指标写入后会生成待确认经验，用于后续选题、写作和视觉策略。</p>
          </div>
        </div>
        <div class="ops-form">
          <select :value="selectedContentPieceId" class="input" :disabled="opsLoading" @change="$emit('update:selectedContentPieceId', $event.target.value)">
            <option value="">选择内容录入指标</option>
            <option v-for="content in contentPieces" :key="content.id" :value="content.id">
              {{ content.title }}
            </option>
          </select>
          <div class="ops-metric-grid">
            <input v-model.number="metricForm.impressions" class="input" type="number" min="0" placeholder="曝光" />
            <input v-model.number="metricForm.likes" class="input" type="number" min="0" placeholder="点赞" />
            <input v-model.number="metricForm.saves" class="input" type="number" min="0" placeholder="收藏" />
            <input v-model.number="metricForm.comments" class="input" type="number" min="0" placeholder="评论" />
            <input v-model.number="metricForm.shares" class="input" type="number" min="0" placeholder="分享" />
            <input v-model.number="metricForm.conversions" class="input" type="number" min="0" placeholder="转化" />
          </div>
          <button class="btn btn-primary mcp-create-btn" :disabled="opsLoading || !selectedContentPieceId" @click="$emit('createMetricSnapshot')">
            写入指标
          </button>
        </div>
      </div>
    </div>
    <div v-if="contentPerformance?.latest_metrics" class="ops-performance">
      <div class="ops-performance-title">{{ contentPerformance.content_piece.title }}</div>
      <div class="ops-performance-signal">{{ getContentPerformanceHint(contentPerformance.latest_metrics) }}</div>
      <div class="ops-performance-grid">
        <div><span>曝光</span><strong>{{ contentPerformance.latest_metrics.impressions }}</strong></div>
        <div><span>点赞</span><strong>{{ contentPerformance.latest_metrics.likes }}</strong></div>
        <div><span>收藏</span><strong>{{ contentPerformance.latest_metrics.saves }}</strong></div>
        <div><span>评论</span><strong>{{ contentPerformance.latest_metrics.comments }}</strong></div>
        <div><span>转化</span><strong>{{ contentPerformance.latest_metrics.conversions }}</strong></div>
        <div><span>互动率</span><strong>{{ formatRate(contentPerformance.latest_metrics.engagement_rate) }}</strong></div>
      </div>
    </div>
    <div v-else class="agent-empty-inline">暂无反馈指标</div>
  </div>
</template>

<script setup>
import {
  getContentPerformanceHint,
  formatRate
} from '../utils/formatters.js'

defineProps({
  opsLoading: { type: Boolean, default: false },
  campaigns: { type: Array, default: () => [] },
  contentPieces: { type: Array, default: () => [] },
  selectedCampaignId: { type: [String, Number, null], default: '' },
  selectedContentPieceId: { type: [String, Number, null], default: '' },
  contentPerformance: { type: Object, default: null },
  campaignForm: { type: Object, default: () => ({ name: '', objective: '' }) },
  contentForm: { type: Object, default: () => ({ title: '', platform: '' }) },
  metricForm: { type: Object, default: () => ({ impressions: 0, likes: 0, saves: 0, comments: 0, shares: 0, conversions: 0 }) }
})

defineEmits([
  'update:selectedCampaignId',
  'update:selectedContentPieceId',
  'createCampaign',
  'createContentPiece',
  'createMetricSnapshot',
  'refresh'
])
</script>
