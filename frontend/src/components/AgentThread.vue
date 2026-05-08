<template>
  <div class="agent-thread-surface">
    <div v-if="!agentRun" class="agent-thread-empty">
      <strong>直接输入任务，Agent 会边执行边记录过程。</strong>
      <span>例如：论文辅导服务，生成公众号选题，并参考历史表现。</span>
    </div>
    <div v-else class="agent-thread-list" aria-label="Agent 对话线程">
      <div class="agent-thread-message agent-thread-message-user agent-thread-kind-user">
        <div class="agent-thread-avatar">你</div>
        <div class="agent-thread-bubble">
          <div class="agent-thread-message-head">
            <strong>运营任务</strong>
            <span>{{ getRunStatusLabel(agentRun.status) }}</span>
          </div>
          <p class="agent-thread-text">{{ agentRun.input_text }}</p>
        </div>
      </div>
      <div class="agent-thread-message agent-thread-message-agent agent-task-window" :class="{ 'agent-tool-call-running': !isAgentRunTerminal(agentRun.status) }">
        <div class="agent-thread-avatar">AI</div>
        <div class="agent-thread-bubble agent-task-window-bubble">
          <div class="agent-task-window-header">
            <div>
              <strong>{{ getAgentTaskWindowTitle() }}</strong>
              <span>{{ getAgentTaskWindowMeta() }}</span>
            </div>
            <span class="agent-status-badge" :class="`status-${agentRun.status}`">{{ getRunStatusLabel(agentRun.status) }}</span>
          </div>
          <details class="agent-trace-details" :open="!isAgentRunTerminal(agentRun.status)">
            <summary>{{ isAgentRunTerminal(agentRun.status) ? '查看执行过程' : '正在思考与执行' }}</summary>
            <ol v-if="agentTaskWindow.traceItems.length" class="agent-thread-list-items">
              <li v-for="item in agentTaskWindow.traceItems" :key="item">{{ item }}</li>
            </ol>
            <p v-else class="agent-thread-text">我正在启动任务并准备选择能力。</p>
          </details>
          <div v-if="agentTaskWindow.streamingText" class="agent-live-output">
            <div class="agent-artifact-head">
              <span>实时生成</span>
              <strong>{{ agentTaskWindow.streamingTitle }}</strong>
            </div>
            <p class="agent-thread-text">{{ agentTaskWindow.streamingText }}</p>
          </div>
          <div v-if="agentTaskWindow.artifact" class="agent-artifact">
            <div class="agent-artifact-head">
              <span>{{ getArtifactLabel(agentTaskWindow.artifact.type) }}</span>
              <strong>{{ getArtifactTitle(agentTaskWindow.artifact) }}</strong>
            </div>
            <div v-if="agentTaskWindow.artifact.type === 'topics'" class="agent-topic-action-list">
              <div
                v-for="topic in (agentTaskWindow.artifact.items || [])"
                :key="topic"
                class="agent-topic-action-card"
              >
                <button
                  class="agent-topic-action"
                  type="button"
                  :disabled="agentLoading"
                  @click="$emit('runDraft', topic)"
                >
                  <span>{{ topic }}</span>
                  <strong>写草稿</strong>
                </button>
                <p v-if="getTopicEvidence(topic)" class="agent-topic-evidence">
                  依据：{{ getTopicEvidence(topic) }}
                </p>
              </div>
            </div>
            <div v-else-if="agentTaskWindow.artifact.type === 'trend_reference'" class="agent-artifact-body">
              <p v-if="agentTaskWindow.artifact.summary">{{ agentTaskWindow.artifact.summary }}</p>
              <div v-if="agentTaskWindow.artifact.source_health?.length" class="trend-evidence-health">
                <span
                  v-for="source in agentTaskWindow.artifact.source_health"
                  :key="source.source_id || source.source_name"
                  :class="`trend-health-${source.status}`"
                >
                  {{ source.source_name }}：{{ getTrendHealthLabel(source) }}
                </span>
              </div>
              <ol v-if="agentTaskWindow.artifact.items?.length" class="trend-evidence-list">
                <li v-for="item in (agentTaskWindow.artifact.items || []).slice(0, 6)" :key="`${item.title}-${item.url}`">
                  <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.title }}</a>
                  <strong v-else>{{ item.title }}</strong>
                  <span v-if="item.source">来源：{{ item.source }}</span>
                  <small v-if="item.summary">{{ summarizeText(item.summary, '', 120) }}</small>
                </li>
              </ol>
              <details v-if="agentTaskWindow.artifact.source_warnings?.length" class="trend-warning-details">
                <summary>{{ agentTaskWindow.artifact.source_warnings.length }} 个来源暂不可用</summary>
                <ul>
                  <li v-for="warning in agentTaskWindow.artifact.source_warnings" :key="warning.source_id || warning.source_name">
                    <strong>{{ warning.source_name }}</strong>
                    <span>{{ warning.reason }}</span>
                  </li>
                </ul>
              </details>
            </div>
            <div v-else-if="agentTaskWindow.artifact.type === 'draft'" class="agent-artifact-body">
              {{ summarizeText(agentTaskWindow.artifact.content, '暂无草稿', 520) }}
            </div>
            <div v-else-if="agentTaskWindow.artifact.type === 'visual_brief'" class="agent-artifact-body">
              <ol>
                <li v-for="point in (agentTaskWindow.artifact.items || []).slice(0, 6)" :key="point">{{ point }}</li>
              </ol>
            </div>
            <div v-else-if="agentTaskWindow.artifact.type === 'image' && agentTaskWindow.artifact.url" class="agent-generated-image-preview">
              <img :src="agentTaskWindow.artifact.url" alt="本次生成的配图" />
              <a :href="agentTaskWindow.artifact.url" target="_blank" rel="noopener noreferrer">打开原图</a>
            </div>
          </div>
          <div v-if="agentTaskWindow.finalText" class="agent-final-output">
            <div class="agent-artifact-head">
              <span>结果</span>
              <strong>最终答复</strong>
            </div>
            <p class="agent-thread-text">{{ agentTaskWindow.finalText }}</p>
            <div v-if="agentGeneratedImageUrl && !agentTaskWindow.artifact?.url" class="agent-generated-image-preview">
              <img :src="agentGeneratedImageUrl" alt="本次生成的配图" />
              <a :href="agentGeneratedImageUrl" target="_blank" rel="noopener noreferrer">打开原图</a>
            </div>
          </div>
          <div v-if="agentTaskNextAction" class="agent-task-next-action">
            <strong>{{ agentTaskNextAction.title }}</strong>
            <button class="agent-link-btn" type="button" :disabled="agentLoading" @click="agentTaskNextAction.handler">
              {{ agentTaskNextAction.label }}
            </button>
          </div>
        </div>
      </div>
    </div>
    <div v-if="agentRun?.status === 'approval_required'" class="agent-approval-panel agent-approval-panel-inline">
      <div class="agent-section-title">需要确认后继续</div>
      <p>本次任务准备调用「{{ getToolDisplayName(agentRun.pending_tool_name) }}」，确认后继续执行。</p>
      <details class="agent-approval-payload">
        <summary>查看调用参数</summary>
        <pre class="agent-json">{{ formatAgentPayload(agentRun.approval_payload || agentRun.pending_tool_payload) }}</pre>
      </details>
      <textarea
        :value="agentRejectReason"
        @input="$emit('update:agentRejectReason', $event.target.value)"
        class="textarea agent-reject-reason"
        placeholder="拒绝原因（可选）"
        :disabled="agentLoading"
      ></textarea>
      <div class="btn-group">
        <button class="btn btn-success" :disabled="agentLoading" @click="$emit('approve')">
          确认继续
        </button>
        <button class="btn btn-danger" :disabled="agentLoading" @click="$emit('reject')">
          拒绝
        </button>
      </div>
    </div>
    <div v-if="agentRun?.status === 'waiting_user_input'" class="agent-approval-panel agent-approval-panel-inline">
      <div class="agent-section-title">补充信息后继续</div>
      <p>{{ agentRun.approval_payload?.question || agentRun.final_output || '请补充关键信息后继续。' }}</p>
      <textarea
        :value="agentHumanReply"
        @input="$emit('update:agentHumanReply', $event.target.value)"
        class="textarea agent-reject-reason"
        placeholder="例如：这次主要推广论文辅导，目标人群是研究生，语气要焦虑痛点+解决方案。"
        :disabled="agentLoading"
      ></textarea>
      <div class="btn-group">
        <button class="btn btn-success" :disabled="agentLoading || !agentHumanReply.trim()" @click="$emit('humanInput', 'answer')">
          继续执行
        </button>
        <button class="agent-link-btn" type="button" :disabled="agentLoading" @click="$emit('humanInput', 'continue')">
          先做初版
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  summarizeText,
  formatAgentPayload,
  getToolDisplayName,
  getRunStatusLabel
} from '../utils/formatters.js'

const props = defineProps({
  messages: { type: Array, default: () => [] },
  agentRun: { type: Object, default: null },
  agentLoading: { type: Boolean, default: false },
  agentResultTopics: { type: Array, default: () => [] },
  agentDraftContent: { type: String, default: '' },
  agentVisualPoints: { type: Array, default: () => [] },
  agentGeneratedImageUrl: { type: String, default: '' },
  agentCostSummaryItems: { type: Array, default: () => [] },
  agentTaskWindow: {
    type: Object,
    default: () => ({ traceItems: [], streamingText: '', streamingTitle: '', artifact: null, finalText: '' })
  },
  agentTaskNextAction: { type: Object, default: null },
  agentRejectReason: { type: String, default: '' },
  agentHumanReply: { type: String, default: '' },
  isAgentRunTerminal: { type: Function, required: true },
  getAgentTaskWindowTitle: { type: Function, required: true },
  getAgentTaskWindowMeta: { type: Function, required: true },
  getArtifactLabel: { type: Function, required: true },
  getArtifactTitle: { type: Function, required: true }
})

const emit = defineEmits([
  'runDraft',
  'runVisual',
  'runImage',
  'approve',
  'reject',
  'humanInput',
  'update:agentRejectReason',
  'update:agentHumanReply'
])

function getTrendHealthLabel(source) {
  const count = Number(source?.item_count || 0)
  if (source?.status === 'failed') return '失败'
  if (source?.status === 'empty') return '无结果'
  return `${count} 条`
}

function getTopicEvidence(topic) {
  const evidence = props.agentTaskWindow?.artifact?.topic_evidence || []
  const item = evidence.find(entry => entry.topic === topic)
  if (!item) return ''
  const ref = item.reference_title ? `《${item.reference_title}》` : '趋势参考'
  const source = item.source ? `，来源：${item.source}` : ''
  return `${ref}${source}`
}
</script>
