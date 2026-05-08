<template>
  <div class="agent-composer-shell">
    <textarea
      :value="agentInput"
      @input="$emit('update:agentInput', $event.target.value)"
      class="textarea agent-composer-input"
      placeholder="输入运营任务，例如：围绕论文辅导服务，生成 5 个小红书选题，并参考已生效经验。"
      :disabled="agentLoading"
    ></textarea>
    <div class="agent-composer-toolbar">
      <div class="agent-composer-controls">
        <button class="agent-mode-chip" type="button" :disabled="agentLoading" @click="$emit('cyclePermission')">
          <span>权限</span>
          <strong>{{ getPermissionModeLabel(agentPermissionMode) }}</strong>
        </button>
        <button class="agent-mode-chip" type="button" :disabled="agentLoading" @click="$emit('togglePublishedSkills')">
          <span>规则</span>
          <strong>{{ agentUsePublishedSkills ? '使用运营规则' : '不使用运营规则' }}</strong>
        </button>
        <button class="agent-mode-chip" type="button" :disabled="agentLoading" @click="$emit('cycleTool')">
          <span>能力</span>
          <strong>{{ agentSelectedToolName ? getToolDisplayName(agentSelectedToolName) : '自动选择能力' }}</strong>
        </button>
        <button class="agent-mode-chip" type="button" :disabled="agentLoading" @click="$emit('cyclePlatform')">
          <span>平台</span>
          <strong>{{ getAgentPlatformLabel(agentPlatformMode) }}</strong>
        </button>
        <button class="agent-inline-button" type="button" @click="$emit('toggleSettings')">
          {{ showAgentRunSettings ? '收起设置' : '高级设置' }}
        </button>
      </div>
      <div class="agent-composer-actions">
        <button
          class="btn btn-primary"
          :disabled="!agentInput.trim() || agentLoading"
          @click="$emit('submit')"
        >
          {{ agentLoading ? '执行中...' : '开始执行' }}
        </button>
        <button class="btn" style="background: #f0f0f0;" @click="$emit('refreshTools')">
          刷新能力
        </button>
      </div>
    </div>
  </div>
  <div v-if="showAgentRunSettings" class="agent-run-settings">
  <div class="agent-explicit-tool-panel">
    <div v-if="agentSelectedToolName" class="agent-advanced-payload-toggle">
      <button class="agent-link-btn" type="button" @click="$emit('toggleAdvanced')">
        {{ showAgentAdvancedPayload ? '收起高级参数' : '展开高级参数' }}
      </button>
      <span>一般不用填写，留空时会按当前任务自动生成参数。</span>
    </div>
    <textarea
      v-if="agentSelectedToolName && showAgentAdvancedPayload"
      :value="agentToolPayloadText"
      @input="$emit('update:toolPayload', $event.target.value)"
      class="textarea agent-tool-payload-input"
      placeholder='仅在需要固定参数时填写 JSON，例如：{"query":"选题"}'
      :disabled="agentLoading"
    ></textarea>
  </div>
  <div class="ops-context-panel">
    <div class="agent-permission-title">关联业务对象</div>
    <select :value="selectedCampaignId" @change="$emit('update:selectedCampaignId', $event.target.value)" class="input" :disabled="opsLoading">
      <option value="">不关联运营活动</option>
      <option v-for="campaign in campaigns" :key="campaign.id" :value="campaign.id">
        {{ campaign.name }}
      </option>
    </select>
    <select :value="selectedContentPieceId" @change="$emit('update:selectedContentPieceId', $event.target.value)" class="input" :disabled="opsLoading">
      <option value="">不关联内容记录</option>
      <option v-for="content in contentPieces" :key="content.id" :value="content.id">
        {{ content.title }}
      </option>
    </select>
    <div v-if="campaigns.length === 0 || contentPieces.length === 0" class="ops-context-hint">
      当前没有可关联的{{ campaigns.length === 0 ? '运营活动' : '' }}{{ campaigns.length === 0 && contentPieces.length === 0 ? '和' : '' }}{{ contentPieces.length === 0 ? '内容记录' : '' }}，需要关联时先到"运营反馈"新建。
    </div>
  </div>
  </div>
</template>

<script setup>
import { getToolDisplayName } from '../utils/formatters.js'

const props = defineProps({
  agentInput: { type: String, default: '' },
  agentLoading: { type: Boolean, default: false },
  agentPermissionMode: { type: String, default: '' },
  agentPlatformMode: { type: String, default: '' },
  agentUsePublishedSkills: { type: Boolean, default: false },
  agentSelectedToolName: { type: String, default: '' },
  showAgentAdvancedPayload: { type: Boolean, default: false },
  showAgentRunSettings: { type: Boolean, default: false },
  agentToolPayloadText: { type: String, default: '' },
  agentPermissionModes: { type: Array, default: () => [] },
  agentPlatformModes: { type: Array, default: () => [] },
  selectedCampaignId: { type: [String, Number], default: '' },
  selectedContentPieceId: { type: [String, Number], default: '' },
  campaigns: { type: Array, default: () => [] },
  contentPieces: { type: Array, default: () => [] },
  opsLoading: { type: Boolean, default: false },
  getPermissionModeLabel: { type: Function, required: true },
  getAgentPlatformLabel: { type: Function, required: true }
})

const emit = defineEmits([
  'update:agentInput',
  'submit',
  'cyclePermission',
  'cyclePlatform',
  'cycleTool',
  'toggleAdvanced',
  'toggleSettings',
  'update:toolPayload',
  'update:selectedCampaignId',
  'update:selectedContentPieceId',
  'togglePublishedSkills',
  'refreshTools'
])
</script>
