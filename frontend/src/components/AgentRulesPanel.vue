<template>
  <div class="agent-side-section agent-section-full">
    <div class="agent-side-header">
      <div class="agent-tool-title">运营规则版本</div>
      <button class="agent-link-btn" :disabled="skillLoading" @click="$emit('loadSkills')">刷新</button>
    </div>
    <div v-if="skillLoading && skills.length === 0" class="loading-small">
      <div class="loading-spinner-small"></div>
    </div>
    <div v-else-if="skills.length === 0" class="agent-empty-inline">暂无运营规则</div>
    <div v-else class="skill-management">
      <div class="skill-list">
        <button
          v-for="skill in skills"
          :key="skill.id"
          class="skill-item"
          :class="{ active: selectedSkillId === skill.id }"
          type="button"
          @click="$emit('selectSkill', skill.id)"
        >
          <span class="skill-name">{{ skill.name }}</span>
          <span class="skill-meta">
            <span>{{ skill.key }}</span>
            <span class="agent-status-badge" :class="`status-${skill.status}`">{{ getSkillStatusLabel(skill.status) }}</span>
          </span>
        </button>
      </div>
      <div v-if="selectedSkill" class="skill-version-panel">
        <div class="skill-version-heading">
          <span>{{ getSkillDisplayTitle(selectedSkill) }}</span>
          <button class="agent-link-btn" :disabled="skillLoading" @click="$emit('refreshSkillVersions')">
            刷新版本
          </button>
        </div>
        <div class="skill-context-summary">
          <span>用途</span>
          <strong>{{ getSkillDescription(selectedSkill) }}</strong>
        </div>
        <div v-if="skillVersions.length === 0" class="agent-empty-inline">暂无版本</div>
        <div v-else class="skill-version-list">
          <div
            v-for="version in skillVersions"
            :key="version.id"
            class="skill-version-item"
            :class="{ published: version.status === 'published' }"
          >
            <div class="skill-version-meta">
              <div>
                <span>v{{ version.version }}</span>
                <strong>{{ getSkillVersionStatusHint(version) }}</strong>
              </div>
              <span class="agent-status-badge" :class="`status-${version.status}`">{{ getSkillStatusLabel(version.status) }}</span>
            </div>
            <div class="skill-version-rule-summary">
              <span>规则摘要</span>
              <strong>{{ getSkillRuleSummary(version) }}</strong>
            </div>
            <div class="skill-version-policy">
              <span>允许能力</span>
              <strong>{{ getSkillAllowedToolsText(version) }}</strong>
            </div>
            <details class="skill-version-detail">
              <summary>查看完整规则</summary>
              <p>{{ version.prompt_rules || '暂无规则说明' }}</p>
            </details>
            <div class="memory-candidate-actions">
              <button class="agent-link-btn" :disabled="skillLoading" @click="$emit('loadSkillVersionEvaluation', version)">
                查看效果
              </button>
              <button
                v-if="version.status !== 'published'"
                class="agent-link-btn"
                :disabled="skillLoading"
                @click="$emit('publishSkillVersion', version)"
              >
                发布此版本
              </button>
            </div>
          </div>
        </div>
        <div v-if="skillVersionEvaluation" class="skill-evaluation-panel">
          <div class="skill-version-heading">
            <span>v{{ skillVersionEvaluation.version }} 规则效果</span>
            <span class="agent-status-badge" :class="`status-${skillVersionEvaluation.status}`">{{ getSkillStatusLabel(skillVersionEvaluation.status) }}</span>
          </div>
          <div class="skill-evaluation-hint">
            <span>当前判断</span>
            <strong>{{ getSkillEvaluationHint(skillVersionEvaluation) }}</strong>
          </div>
          <div class="skill-evaluation-grid">
            <div><span>任务</span><strong>{{ skillVersionEvaluation.run_count }}</strong></div>
            <div><span>内容</span><strong>{{ skillVersionEvaluation.linked_content_count }}</strong></div>
            <div><span>指标</span><strong>{{ skillVersionEvaluation.metric_snapshot_count }}</strong></div>
            <div><span>基数</span><strong>{{ skillVersionEvaluation.total_exposure_basis }}</strong></div>
            <div><span>曝光</span><strong>{{ skillVersionEvaluation.total_impressions }}</strong></div>
            <div><span>转化</span><strong>{{ skillVersionEvaluation.total_conversions }}</strong></div>
            <div><span>互动率</span><strong>{{ formatRate(skillVersionEvaluation.average_engagement_rate) }}</strong></div>
            <div><span>转化率</span><strong>{{ formatRate(skillVersionEvaluation.average_conversion_rate) }}</strong></div>
            <div><span>综合分</span><strong>{{ formatScore(skillVersionEvaluation.weighted_performance_score) }}</strong></div>
            <div>
              <span>置信度</span>
              <strong :class="`confidence-${skillVersionEvaluation.confidence_level}`">
                {{ getConfidenceLabel(skillVersionEvaluation.confidence_level) }} {{ skillVersionEvaluation.confidence_score }}
              </strong>
            </div>
          </div>
          <div v-if="skillVersionEvaluation.confidence_reasons?.length" class="skill-confidence-reasons">
            <span v-for="reason in skillVersionEvaluation.confidence_reasons" :key="reason">{{ reason }}</span>
          </div>
          <div class="memory-candidate-actions">
            <button
              class="agent-link-btn"
              :disabled="skillLoading || skillVersionEvaluation.confidence_level === 'low'"
              @click="$emit('generateSkillEvolutionCandidate')"
            >
              生成优化建议
            </button>
          </div>
          <div v-if="skillVersionEvaluation.recent_runs?.length" class="skill-evaluation-runs">
            <div v-for="run in skillVersionEvaluation.recent_runs" :key="run.run_id" class="skill-evaluation-run">
              <span>{{ run.title }}</span>
              <span>{{ getRunStatusLabel(run.status) }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  getSkillStatusLabel,
  getSkillDisplayTitle,
  getSkillDescription,
  getSkillRuleSummary,
  getSkillAllowedToolsText,
  getSkillVersionStatusHint,
  getSkillEvaluationHint,
  getConfidenceLabel,
  getRunStatusLabel,
  formatRate,
  formatScore
} from '../utils/formatters.js'

defineProps({
  skillLoading: { type: Boolean, default: false },
  skills: { type: Array, default: () => [] },
  selectedSkillId: { type: [String, Number, null], default: null },
  selectedSkill: { type: Object, default: null },
  skillVersions: { type: Array, default: () => [] },
  skillVersionEvaluation: { type: Object, default: null }
})

defineEmits([
  'loadSkills',
  'selectSkill',
  'refreshSkillVersions',
  'loadSkillVersionEvaluation',
  'publishSkillVersion',
  'generateSkillEvolutionCandidate'
])
</script>
