<template>
  <div v-if="agentRun && activeAgentSection === 'run' && showAgentRunDetails" class="agent-run-result">
    <div class="workflow-info-item">
      <span class="workflow-info-label">任务 ID：</span>
      <span class="workflow-info-value">{{ agentRun.id }}</span>
    </div>
    <div class="workflow-info-item">
      <span class="workflow-info-label">状态：</span>
      <span class="workflow-info-value">{{ getRunStatusLabel(agentRun.status) }}</span>
    </div>
    <div class="workflow-info-item">
      <span class="workflow-info-label">权限：</span>
      <span class="workflow-info-value">{{ getPermissionModeLabel(agentRun.permission_mode || agentRun.metadata?.permission_mode) }}</span>
    </div>
    <div class="workflow-info-item">
      <span class="workflow-info-label">运营规则：</span>
      <span class="workflow-info-value">{{ agentRun.metadata?.use_published_skills ? '已启用' : '未启用' }}</span>
    </div>
    <div class="agent-report-panel">
      <div class="agent-report-header">
        <div class="agent-section-title">任务复盘报告</div>
        <div class="agent-report-actions">
          <button class="agent-link-btn" :disabled="agentRunAIEvaluationLoading || !agentRunReport" @click="$emit('aiEvaluate')">
            {{ agentRunAIEvaluationLoading ? 'AI 分析中' : 'AI 分析' }}
          </button>
          <button class="agent-link-btn" :disabled="agentRunReportLoading" @click="$emit('refreshReport')">
            {{ agentRunReportLoading ? '加载中' : '刷新报告' }}
          </button>
        </div>
      </div>
      <div v-if="agentRunReportLoading" class="loading-small">
        <div class="loading-spinner-small"></div>
      </div>
      <div v-else-if="!agentRunReport" class="agent-empty-inline">暂无复盘报告</div>
      <template v-else>
        <div
          v-if="agentRunReport.quality_score"
          class="agent-report-score"
          :class="`score-${agentRunReport.quality_score.level}`"
        >
          <div class="agent-report-score-main">
            <span>任务评分</span>
            <strong>{{ agentRunReport.quality_score.score }}</strong>
            <em>{{ agentRunReport.quality_score.label }}</em>
          </div>
          <div class="agent-report-score-body">
            <div v-if="agentRunReport.quality_score.issues?.length" class="agent-report-issue-list">
              <div
                v-for="issue in agentRunReport.quality_score.issues.slice(0, 4)"
                :key="`${issue.category}-${issue.title}`"
                class="agent-report-issue-item"
              >
                <span class="agent-report-issue-impact">-{{ issue.impact }}</span>
                <div>
                  <div class="agent-report-issue-title">{{ issue.title }}</div>
                  <div class="agent-report-issue-evidence">{{ issue.evidence }}</div>
                </div>
                <span class="agent-status-badge" :class="`status-${issue.severity}`">{{ issue.severity }}</span>
              </div>
            </div>
            <div v-else class="agent-report-strengths">
              <span v-for="strength in agentRunReport.quality_score.strengths" :key="strength">{{ strength }}</span>
            </div>
          </div>
        </div>
        <div v-if="agentRunAIEvaluation" class="agent-ai-evaluation-panel">
          <div class="agent-subsection-title">AI 分析结果</div>
          <div class="agent-ai-evaluation-grid">
            <div><span>业务贴合</span><strong>{{ agentRunAIEvaluation.ai_evaluation.business_alignment_score }}</strong></div>
            <div><span>能力使用</span><strong>{{ agentRunAIEvaluation.ai_evaluation.tool_use_score }}</strong></div>
            <div><span>经验/规则</span><strong>{{ agentRunAIEvaluation.ai_evaluation.memory_skill_score }}</strong></div>
            <div><span>优化优先级</span><strong>{{ getPriorityLabel(agentRunAIEvaluation.ai_evaluation.evolution_priority) }}</strong></div>
          </div>
          <div class="agent-ai-evaluation-text">
            <strong>整体判断</strong>
            <p>{{ agentRunAIEvaluation.ai_evaluation.overall_judgement }}</p>
            <strong>完成度</strong>
            <p>{{ agentRunAIEvaluation.ai_evaluation.completion_assessment }}</p>
          </div>
          <div v-if="agentRunAIEvaluation.ai_evaluation.issues?.length" class="agent-ai-issue-list">
            <div
              v-for="issue in agentRunAIEvaluation.ai_evaluation.issues.slice(0, 4)"
              :key="`${issue.category}-${issue.evidence}`"
              class="agent-ai-issue-item"
            >
              <span class="agent-status-badge" :class="`status-${issue.severity}`">{{ issue.severity }}</span>
              <div>
                <strong>{{ issue.analysis }}</strong>
                <p>{{ issue.evidence }}</p>
                <small>{{ issue.recommendation }}</small>
              </div>
            </div>
          </div>
          <div v-if="agentRunAIEvaluation.created_candidate" class="agent-ai-candidate">
            <span class="agent-status-badge status-candidate">待确认</span>
            <div>
              <strong>{{ agentRunAIEvaluation.created_candidate.title }}</strong>
              <p>{{ agentRunAIEvaluation.reason }}</p>
            </div>
          </div>
          <div v-else class="agent-ai-candidate muted">
            {{ agentRunAIEvaluation.reason }}
          </div>
        </div>
        <div class="agent-report-grid">
          <div><span>状态</span><strong>{{ getRunStatusLabel(agentRunReport.run.status) }}</strong></div>
          <div><span>耗时</span><strong>{{ formatReportDuration(agentRunReport.summary.duration_ms) }}</strong></div>
          <div><span>事件</span><strong>{{ agentRunReport.summary.event_count }}</strong></div>
          <div><span>能力调用</span><strong>{{ agentRunReport.summary.tool_call_count }}</strong></div>
          <div><span>失败调用</span><strong>{{ agentRunReport.summary.failed_tool_call_count }}</strong></div>
          <div><span>待确认</span><strong>{{ agentRunReport.summary.approval_required_count }}</strong></div>
          <div><span>经验</span><strong>{{ agentRunReport.summary.memory_count }}</strong></div>
          <div><span>规则</span><strong>{{ agentRunReport.summary.skill_count }}</strong></div>
          <div><span>指标</span><strong>{{ agentRunReport.summary.metric_snapshot_count }}</strong></div>
          <div><span>互动率</span><strong>{{ agentRunReport.summary.latest_engagement_rate == null ? '-' : formatRate(agentRunReport.summary.latest_engagement_rate) }}</strong></div>
          <div><span>转化率</span><strong>{{ agentRunReport.summary.latest_conversion_rate == null ? '-' : formatRate(agentRunReport.summary.latest_conversion_rate) }}</strong></div>
        </div>
        <div
          v-if="agentRunReport.operations?.campaign?.id || agentRunReport.operations?.content_piece?.id"
          class="agent-report-section"
        >
          <div class="agent-subsection-title">运营关联</div>
          <div class="agent-report-chip-row">
            <span v-if="agentRunReport.operations?.campaign?.name">活动: {{ agentRunReport.operations.campaign.name }}</span>
            <span v-if="agentRunReport.operations?.content_piece?.title">内容: {{ agentRunReport.operations.content_piece.title }}</span>
            <span v-if="agentRunReport.operations?.content_piece?.platform">平台: {{ agentRunReport.operations.content_piece.platform }}</span>
          </div>
        </div>
        <div v-if="agentRunReport.operations?.latest_metrics?.id" class="agent-report-section">
          <div class="agent-subsection-title">最新指标</div>
          <div class="agent-report-metrics">
            <span>曝光 {{ formatInteger(agentRunReport.operations.latest_metrics.impressions) }}</span>
            <span>浏览 {{ formatInteger(agentRunReport.operations.latest_metrics.views) }}</span>
            <span>点赞 {{ formatInteger(agentRunReport.operations.latest_metrics.likes) }}</span>
            <span>收藏 {{ formatInteger(agentRunReport.operations.latest_metrics.saves) }}</span>
            <span>评论 {{ formatInteger(agentRunReport.operations.latest_metrics.comments) }}</span>
            <span>分享 {{ formatInteger(agentRunReport.operations.latest_metrics.shares) }}</span>
            <span>转化 {{ formatInteger(agentRunReport.operations.latest_metrics.conversions) }}</span>
          </div>
        </div>
        <div
          v-if="agentRunReport.memory_context?.length || agentRunReport.skill_context?.length || agentRunReport.skill_versions?.length"
          class="agent-report-section"
        >
          <div class="agent-subsection-title">决策上下文</div>
          <div class="agent-report-context-grid">
            <div v-if="agentRunReport.memory_context?.length">
              <span class="agent-report-context-label">经验</span>
              <ol>
                <li v-for="memory in agentRunReport.memory_context.slice(0, 3)" :key="memory">{{ memory }}</li>
              </ol>
            </div>
            <div v-if="agentRunReport.skill_versions?.length">
              <span class="agent-report-context-label">运营规则版本</span>
              <div class="agent-report-chip-row">
                <span v-for="version in agentRunReport.skill_versions.slice(0, 4)" :key="version.version_id || version.skill_id">
                  {{ formatSkillVersionLabel(version) }}
                </span>
              </div>
            </div>
          </div>
        </div>
        <div v-if="agentRunReport.recent_errors?.length" class="agent-report-section agent-report-errors">
          <div class="agent-subsection-title">最近错误</div>
          <div v-for="error in agentRunReport.recent_errors" :key="`${error.source}-${error.created_at}`" class="agent-report-error-item">
            <span>{{ error.source }}</span>
            <strong>{{ error.message }}</strong>
          </div>
        </div>
        <div v-if="agentRunReport.quality_score?.recommended_actions?.length" class="agent-report-section">
          <div class="agent-subsection-title">建议动作</div>
          <ol class="agent-report-action-list">
            <li v-for="action in agentRunReport.quality_score.recommended_actions" :key="action">{{ action }}</li>
          </ol>
        </div>
      </template>
    </div>
    <div v-if="agentMemoryLoadEvent" class="agent-memory-context">
      <div class="agent-section-title">本次使用经验</div>
      <div class="agent-memory-summary">
        <span class="agent-memory-count">{{ agentLoadedMemoryCount }}</span>
        <span>条已生效经验进入本次任务</span>
        <span class="agent-memory-sequence">事件 #{{ agentMemoryLoadEvent.sequence }}</span>
      </div>
      <div v-if="agentLoadedMemories.length === 0" class="agent-empty-inline">
        本次没有匹配的已生效经验。待确认或已忽略经验不会进入任务执行。
      </div>
      <ol v-else class="agent-memory-list">
        <li v-for="(memory, index) in agentLoadedMemories" :key="`${index}-${memory}`" class="agent-memory-item">
          <span class="agent-memory-index">{{ index + 1 }}</span>
          <span class="agent-memory-content">{{ memory }}</span>
        </li>
      </ol>
    </div>
    <div v-if="agentSkillLoadEvent" class="agent-memory-context agent-skill-context">
      <div class="agent-section-title">本次使用运营规则</div>
      <div class="agent-memory-summary">
        <span class="agent-memory-count">{{ agentLoadedSkillCount }}</span>
        <span>条已发布运营规则进入本次任务</span>
        <span class="agent-memory-sequence">事件 #{{ agentSkillLoadEvent.sequence }}</span>
      </div>
      <div v-if="agentLoadedSkillRules.length === 0" class="agent-empty-inline">
        本次未启用或未匹配到已发布运营规则。
      </div>
      <ol v-else class="agent-memory-list">
        <li v-for="(rule, index) in agentLoadedSkillRules" :key="`${index}-${rule}`" class="agent-memory-item">
          <span class="agent-memory-index">{{ index + 1 }}</span>
          <span class="agent-memory-content">{{ rule }}</span>
        </li>
      </ol>
    </div>
    <div v-if="agentRun.plan?.length" class="agent-plan">
      <div class="agent-section-title">执行计划</div>
      <ol>
        <li v-for="item in agentRun.plan" :key="item">{{ item }}</li>
      </ol>
    </div>
    <div v-if="agentReadableResult" class="agent-output">
      <div class="agent-section-title">执行结果</div>
      <div>{{ agentReadableResult }}</div>
    </div>
    <div class="agent-tool-audit">
      <div class="agent-section-title">能力调用记录</div>
      <div v-if="agentToolCalls.length === 0" class="agent-empty-inline">暂无能力调用记录</div>
      <div v-else class="agent-tool-call-list">
        <div v-for="call in agentToolCalls" :key="call.id" class="agent-tool-call-item">
          <div class="agent-tool-call-summary">
            <div class="agent-tool-call-main">
              <span class="agent-tool-call-name">{{ getToolDisplayName(call.tool_name) }}</span>
              <span class="agent-tool-call-purpose">{{ getToolPurposeText(call) }}</span>
            </div>
            <span class="agent-status-badge" :class="`status-${call.status}`">{{ getRunStatusLabel(call.status) }}</span>
            <span class="agent-tool-call-meta">{{ call.duration_ms || 0 }}ms</span>
          </div>
          <div class="agent-tool-call-readable">
            <div class="agent-tool-readable-block">
              <span>为什么调用</span>
              <p>{{ getToolDecisionText(call) }}</p>
            </div>
            <div class="agent-tool-readable-block">
              <span>使用输入</span>
              <p>{{ getToolInputSummary(call) }}</p>
            </div>
            <div class="agent-tool-readable-block">
              <span>产出结果</span>
              <p>{{ getToolOutputSummary(call) }}</p>
            </div>
            <div v-if="call.error_message" class="agent-tool-call-error">
              {{ call.error_message }}
            </div>
            <details class="agent-tool-raw-details">
              <summary>查看技术参数</summary>
              <div class="agent-tool-call-body">
                <div>
                  <div class="agent-subsection-title">输入</div>
                  <pre class="agent-json">{{ formatAgentPayload(call.input_payload) }}</pre>
                </div>
                <div>
                  <div class="agent-subsection-title">输出</div>
                  <pre class="agent-json">{{ formatAgentPayload(call.output_payload) }}</pre>
                </div>
              </div>
            </details>
          </div>
        </div>
      </div>
    </div>
    <div v-if="agentEvents.length" class="agent-events">
      <div class="agent-section-title">事件流</div>
      <div class="agent-event-list">
        <div v-for="event in agentEvents" :key="event.id" class="agent-event-item">
          <div class="agent-event-header">
            <span class="agent-event-sequence">#{{ event.sequence }}</span>
            <span class="agent-event-type">{{ event.type }}</span>
            <span class="agent-event-time">{{ formatEventTime(event.created_at) }}</span>
          </div>
          <div class="agent-event-message">{{ event.message }}</div>
          <pre v-if="Object.keys(event.payload || {}).length" class="agent-json">{{ formatAgentPayload(event.payload) }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  getRunStatusLabel,
  getPriorityLabel,
  formatRate,
  formatInteger,
  formatReportDuration,
  formatSkillVersionLabel,
  formatEventTime,
  formatAgentPayload,
  getToolDisplayName,
  getToolPurposeText,
  getToolDecisionText,
  getToolInputSummary,
  getToolOutputSummary
} from '../utils/formatters.js'

defineProps({
  agentRun: { type: Object, default: null },
  agentRunReport: { type: Object, default: null },
  agentRunReportLoading: { type: Boolean, default: false },
  agentRunAIEvaluation: { type: Object, default: null },
  agentRunAIEvaluationLoading: { type: Boolean, default: false },
  showAgentRunDetails: { type: Boolean, default: false },
  agentToolCalls: { type: Array, default: () => [] },
  agentEvents: { type: Array, default: () => [] },
  agentLoadedMemories: { type: Array, default: () => [] },
  agentLoadedSkillRules: { type: Array, default: () => [] },
  agentLoadedMemoryCount: { type: Number, default: 0 },
  agentLoadedSkillCount: { type: Number, default: 0 },
  agentMemoryLoadEvent: { type: Object, default: null },
  agentSkillLoadEvent: { type: Object, default: null },
  agentReadableResult: { type: String, default: '' },
  activeAgentSection: { type: String, default: 'run' },
  getPermissionModeLabel: { type: Function, required: true }
})

defineEmits(['toggleDetails', 'refreshReport', 'aiEvaluate'])
</script>
