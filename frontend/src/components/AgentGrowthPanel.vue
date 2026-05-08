<template>
  <div class="agent-side-section agent-section-full">
    <div class="agent-side-header">
      <div class="agent-tool-title">优化建议</div>
      <button class="agent-link-btn" :disabled="evolutionLoading" @click="$emit('loadEvolutionCandidates')">刷新</button>
    </div>
    <button
      class="btn btn-primary mcp-create-btn"
      :disabled="evolutionLoading || approvedMemories.length === 0"
      @click="$emit('generateEvolutionCandidates')"
    >
      {{ evolutionLoading ? '处理中...' : '从经验生成优化建议' }}
    </button>
    <div v-if="evolutionLoading" class="loading-small">
      <div class="loading-spinner-small"></div>
    </div>
    <div v-else-if="actionableEvolutionCandidates.length === 0" class="agent-empty-inline">暂无待处理优化建议</div>
    <div v-else class="evolution-candidate-list">
      <div v-for="candidate in actionableEvolutionCandidates" :key="candidate.id" class="evolution-candidate-item">
        <div class="evolution-card-header">
          <div>
            <div class="evolution-candidate-title">{{ candidate.title }}</div>
            <div class="evolution-card-subtitle">
              {{ getEvolutionSourceLabel(candidate) }} · {{ getEvolutionTypeLabel(candidate.candidate_type) }}
            </div>
          </div>
          <span class="agent-status-badge" :class="`status-${candidate.status}`">{{ getCandidateStatusLabel(candidate.status) }}</span>
        </div>
        <div class="evolution-review-hint">
          <span>处理建议</span>
          <strong>{{ getEvolutionDecisionHint(candidate) }}</strong>
        </div>
        <div class="evolution-candidate-description">{{ getEvolutionSummary(candidate) }}</div>
        <div class="evolution-change-grid">
          <div>
            <span>影响位置</span>
            <strong>{{ getEvolutionTargetLabel(candidate.proposed_change?.target) }}</strong>
          </div>
          <div>
            <span>证据</span>
            <strong>{{ getEvolutionEvidenceText(candidate) }}</strong>
          </div>
        </div>
        <div v-if="candidate.proposed_change?.action" class="evolution-action-summary">
          <span>建议动作</span>
          <strong>{{ candidate.proposed_change.action }}</strong>
        </div>
        <details class="evolution-detail">
          <summary>查看技术细节</summary>
          <div class="evolution-detail-grid">
            <div><span>原始目标</span><strong>{{ candidate.proposed_change?.target || '-' }}</strong></div>
            <div><span>保护边界</span><strong>{{ candidate.proposed_change?.guardrail || 'candidate_only_no_auto_publish' }}</strong></div>
            <div><span>候选 ID</span><strong>{{ shortId(candidate.id) }}</strong></div>
            <div><span>创建时间</span><strong>{{ formatDateTime(candidate.created_at) }}</strong></div>
          </div>
        </details>
        <div v-if="candidate.status === 'candidate'" class="memory-candidate-actions">
          <button class="agent-link-btn" :disabled="evolutionLoading" @click="$emit('approveEvolutionCandidate', candidate.id)">采纳</button>
          <button class="agent-link-btn" :disabled="evolutionLoading" @click="$emit('rejectEvolutionCandidate', candidate.id)">忽略</button>
        </div>
        <div v-else-if="candidate.status === 'approved'" class="memory-candidate-actions">
          <button class="agent-link-btn" :disabled="evolutionLoading" @click="$emit('publishEvolutionCandidate', candidate.id)">发布为运营规则</button>
          <button class="agent-link-btn" :disabled="evolutionLoading" @click="$emit('rejectEvolutionCandidate', candidate.id)">撤回</button>
        </div>
        <div class="memory-candidate-actions">
          <button class="agent-link-btn" :disabled="evolutionImpactLoadingId === candidate.id" @click="$emit('loadEvolutionImpact', candidate.id)">
            {{ evolutionImpactLoadingId === candidate.id ? '查看中' : '查看效果' }}
          </button>
          <button class="agent-link-btn" :disabled="evolutionLineageLoadingId === candidate.id" @click="$emit('loadEvolutionLineage', candidate.id)">
            {{ evolutionLineageLoadingId === candidate.id ? '加载中' : '查看来源链' }}
          </button>
        </div>
        <div v-if="evolutionImpact?.candidate?.id === candidate.id" class="evolution-impact-panel">
          <div class="skill-version-heading">
            <span>效果追踪</span>
            <span class="agent-status-badge" :class="`status-${evolutionImpact.lifecycle_status}`">{{ getCandidateStatusLabel(evolutionImpact.lifecycle_status) }}</span>
          </div>
          <div class="evolution-impact-grid">
            <div><span>来源任务</span><strong>{{ evolutionImpact.source_run?.title || '-' }}</strong></div>
            <div><span>发布规则</span><strong>{{ evolutionImpact.published_skill?.skill_key || '-' }}</strong></div>
            <div><span>版本</span><strong>{{ evolutionImpact.published_skill?.version ? `v${evolutionImpact.published_skill.version}` : '-' }}</strong></div>
            <div><span>方向</span><strong>{{ getImpactDirectionLabel(evolutionImpact.comparison?.direction) }}</strong></div>
            <div><span>当前分</span><strong>{{ formatScore(evolutionImpact.current_evaluation?.weighted_performance_score) }}</strong></div>
            <div><span>基线分</span><strong>{{ formatScore(evolutionImpact.baseline_evaluation?.weighted_performance_score) }}</strong></div>
            <div><span>任务样本</span><strong>{{ evolutionImpact.current_evaluation?.run_count || 0 }}</strong></div>
            <div><span>指标样本</span><strong>{{ evolutionImpact.current_evaluation?.metric_snapshot_count || 0 }}</strong></div>
          </div>
          <div class="evolution-impact-reason">{{ evolutionImpact.comparison?.reason }}</div>
          <ol v-if="evolutionImpact.next_actions?.length" class="evolution-impact-actions">
            <li v-for="action in evolutionImpact.next_actions" :key="action">{{ action }}</li>
          </ol>
          <div v-if="candidate.status === 'published'" class="memory-candidate-actions">
            <button class="agent-link-btn" :disabled="evolutionExperimentLoadingId === candidate.id" @click="$emit('createEvolutionExperiments', candidate.id)">
              {{ evolutionExperimentLoadingId === candidate.id ? '生成中' : '生成测试任务' }}
            </button>
            <button
              class="agent-link-btn"
              :disabled="evolutionExperimentReviewLoadingId === candidate.id || !evolutionImpact.experiment_summary?.metric_snapshot_count"
              @click="$emit('reviewEvolutionExperiments', candidate.id)"
            >
              {{ evolutionExperimentReviewLoadingId === candidate.id ? '复盘中' : 'AI 复盘测试' }}
            </button>
          </div>
          <div v-if="evolutionImpact.experiment_summary" class="evolution-experiment-summary">
            <div><span>测试总数</span><strong>{{ evolutionImpact.experiment_summary.total_count || 0 }}</strong></div>
            <div><span>待启动</span><strong>{{ evolutionImpact.experiment_summary.draft_count || 0 }}</strong></div>
            <div><span>已完成</span><strong>{{ evolutionImpact.experiment_summary.completed_count || 0 }}</strong></div>
            <div><span>指标样本</span><strong>{{ evolutionImpact.experiment_summary.metric_snapshot_count || 0 }}</strong></div>
            <div><span>互动率</span><strong>{{ formatRate(evolutionImpact.experiment_summary.average_engagement_rate) }}</strong></div>
            <div><span>转化率</span><strong>{{ formatRate(evolutionImpact.experiment_summary.average_conversion_rate) }}</strong></div>
          </div>
          <div v-if="evolutionImpact.experiment_summary?.next_action" class="evolution-experiment-next">
            {{ evolutionImpact.experiment_summary.next_action }}
          </div>
          <div v-if="evolutionImpact.candidate?.eval_result?.experiment_review" class="evolution-review-panel">
            <div class="agent-subsection-title">AI 测试复盘</div>
            <div class="evolution-review-grid">
              <div><span>建议</span><strong>{{ getExperimentDecisionLabel(evolutionImpact.candidate.eval_result.experiment_review.recommended_decision) }}</strong></div>
              <div><span>证据等级</span><strong>{{ getEvidenceLevelLabel(evolutionImpact.candidate.eval_result.experiment_review.evidence_level) }}</strong></div>
              <div><span>置信度</span><strong>{{ evolutionImpact.candidate.eval_result.experiment_review.confidence || 0 }}</strong></div>
            </div>
            <div class="evolution-review-judgement">
              {{ evolutionImpact.candidate.eval_result.experiment_review.overall_judgement }}
            </div>
            <div v-if="evolutionImpact.candidate.eval_result.experiment_review.key_findings?.length" class="evolution-review-findings">
              <div
                v-for="finding in evolutionImpact.candidate.eval_result.experiment_review.key_findings"
                :key="`${finding.category}-${finding.evidence}`"
                class="evolution-review-finding"
              >
                <span class="agent-status-badge" :class="`status-${finding.severity}`">{{ finding.severity }}</span>
                <strong>{{ finding.category }}</strong>
                <p>{{ finding.analysis }}</p>
                <em>{{ finding.evidence }}</em>
              </div>
            </div>
            <ol v-if="evolutionImpact.candidate.eval_result.experiment_review.next_actions?.length" class="evolution-impact-actions">
              <li v-for="action in evolutionImpact.candidate.eval_result.experiment_review.next_actions" :key="action">{{ action }}</li>
            </ol>
            <div v-if="hasReviewFollowupProposal(evolutionImpact.candidate.eval_result.experiment_review)" class="evolution-review-proposal">
              <span>后续优化建议</span>
              <strong>{{ evolutionImpact.candidate.eval_result.experiment_review.followup_proposal?.target || '运营策略' }}</strong>
              <p>{{ evolutionImpact.candidate.eval_result.experiment_review.followup_proposal?.action }}</p>
            </div>
            <div class="memory-candidate-actions">
              <button
                class="agent-link-btn"
                :disabled="evolutionReviewCandidateLoadingId === candidate.id || !hasReviewFollowupProposal(evolutionImpact.candidate.eval_result.experiment_review)"
                @click="$emit('createCandidateFromExperimentReview', candidate.id)"
              >
                {{ evolutionReviewCandidateLoadingId === candidate.id ? '创建中' : '转成优化建议' }}
              </button>
            </div>
          </div>
          <div v-if="evolutionImpact.experiment_runs?.length" class="evolution-experiment-list">
            <div class="agent-subsection-title">测试任务</div>
            <div
              v-for="run in evolutionImpact.experiment_runs"
              :key="run.id"
              class="evolution-experiment-item"
            >
              <button class="evolution-experiment-main" type="button" @click="$emit('selectRun', run.id)">
                <span>{{ run.experiment_variant || '测试组' }}</span>
                <strong>{{ run.title }}</strong>
                <em>{{ getRunStatusLabel(run.status) }}</em>
              </button>
              <button
                v-if="run.status === 'experiment_draft'"
                class="agent-link-btn"
                :disabled="evolutionExperimentStartLoadingId === run.id"
                @click="$emit('startEvolutionExperiment', candidate.id, run.id)"
              >
                {{ evolutionExperimentStartLoadingId === run.id ? '启动中' : '启动' }}
              </button>
            </div>
          </div>
        </div>
        <div v-if="evolutionLineage?.candidate?.id === candidate.id" class="evolution-lineage-panel">
          <div class="skill-version-heading">
            <span>来源链</span>
            <span class="agent-status-badge status-active">{{ evolutionLineage.summary?.node_count || 0 }} 节点</span>
          </div>
          <div class="evolution-lineage-summary">
            <div><span>测试任务</span><strong>{{ evolutionLineage.summary?.experiment_run_count || 0 }}</strong></div>
            <div><span>内容</span><strong>{{ evolutionLineage.summary?.content_piece_count || 0 }}</strong></div>
            <div><span>指标</span><strong>{{ evolutionLineage.summary?.metric_snapshot_count || 0 }}</strong></div>
            <div><span>后续建议</span><strong>{{ evolutionLineage.summary?.child_candidate_count || 0 }}</strong></div>
          </div>
          <div class="evolution-lineage-flow">
            <button
              v-for="node in evolutionLineage.nodes"
              :key="node.id"
              class="evolution-lineage-node"
              type="button"
              @click="$emit('lineageNodeClick', node)"
            >
              <span>{{ getLineageNodeTypeLabel(node.node_type) }}</span>
              <strong>{{ node.title }}</strong>
              <em>{{ node.status || '-' }}</em>
            </button>
          </div>
          <div v-if="evolutionLineage.edges?.length" class="evolution-lineage-edges">
            <div v-for="edge in evolutionLineage.edges" :key="`${edge.from_id}-${edge.to_id}-${edge.label}`">
              <span>{{ getLineageNodeTitle(edge.from_id, evolutionLineage) }}</span>
              <strong>{{ edge.label }}</strong>
              <span>{{ getLineageNodeTitle(edge.to_id, evolutionLineage) }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  getEvolutionTypeLabel,
  getEvolutionSourceLabel,
  getEvolutionTargetLabel,
  getEvolutionEvidenceText,
  getEvolutionSummary,
  getEvolutionDecisionHint,
  getImpactDirectionLabel,
  getExperimentDecisionLabel,
  getEvidenceLevelLabel,
  getLineageNodeTypeLabel,
  hasReviewFollowupProposal,
  getCandidateStatusLabel,
  getRunStatusLabel,
  formatScore,
  formatRate,
  shortId,
  formatDateTime
} from '../utils/formatters.js'

const props = defineProps({
  evolutionLoading: { type: Boolean, default: false },
  approvedMemories: { type: Array, default: () => [] },
  actionableEvolutionCandidates: { type: Array, default: () => [] },
  evolutionImpact: { type: Object, default: null },
  evolutionImpactLoadingId: { type: [String, Number, null], default: null },
  evolutionLineage: { type: Object, default: null },
  evolutionLineageLoadingId: { type: [String, Number, null], default: null },
  evolutionExperimentLoadingId: { type: [String, Number, null], default: null },
  evolutionExperimentStartLoadingId: { type: [String, Number, null], default: null },
  evolutionExperimentReviewLoadingId: { type: [String, Number, null], default: null },
  evolutionReviewCandidateLoadingId: { type: [String, Number, null], default: null },
  getLineageNodeTitle: { type: Function, default: () => '' }
})

defineEmits([
  'loadEvolutionCandidates',
  'generateEvolutionCandidates',
  'approveEvolutionCandidate',
  'rejectEvolutionCandidate',
  'publishEvolutionCandidate',
  'loadEvolutionImpact',
  'loadEvolutionLineage',
  'createEvolutionExperiments',
  'reviewEvolutionExperiments',
  'createCandidateFromExperimentReview',
  'startEvolutionExperiment',
  'selectRun',
  'lineageNodeClick'
])
</script>
