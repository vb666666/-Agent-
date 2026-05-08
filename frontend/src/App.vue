<template>
  <!-- 登录/注册页面 -->
  <div v-if="!isLoggedIn" class="auth-page">
    <div class="auth-container">
      <div class="auth-card">
        <h2>{{ isLoginMode ? '登录' : '注册' }}</h2>
        <form @submit.prevent="handleAuth">
          <div class="form-group">
            <label>用户名</label>
            <input 
              v-model="authForm.username" 
              type="text" 
              class="input"
              placeholder="请输入用户名（至少3个字符）"
              required 
              minlength="3"
            />
          </div>
          <div class="form-group">
            <label>密码</label>
            <input 
              v-model="authForm.password" 
              type="password" 
              class="input"
              placeholder="请输入密码（至少6个字符）"
              required 
              minlength="6"
            />
          </div>
          <div v-if="authError" class="auth-error">
            {{ authError }}
          </div>
          <button 
            type="submit" 
            class="btn btn-primary auth-btn"
            :disabled="authLoading"
          >
            {{ authLoading ? '处理中...' : (isLoginMode ? '登录' : '注册') }}
          </button>
        </form>
        <div class="auth-switch">
          <span v-if="isLoginMode">
            还没有账号？
            <a href="#" @click.prevent="isLoginMode = false">立即注册</a>
          </span>
          <span v-else>
            已有账号？
            <a href="#" @click.prevent="isLoginMode = true">立即登录</a>
          </span>
        </div>
      </div>
    </div>
  </div>

  <!-- 主应用页面 -->
  <div v-else class="app-layout" :class="{ 'agent-mode': activeWorkspace === 'agent' }">
    <!-- 历史记录侧边栏 -->
    <div v-if="activeWorkspace === 'workflow'" class="sidebar" :class="{ collapsed: !sidebarOpen }">
      <div class="sidebar-header">
        <h3 v-if="sidebarOpen">历史记录</h3>
        <button class="sidebar-toggle" @click="sidebarOpen = !sidebarOpen">
          {{ sidebarOpen ? '◀' : '▶' }}
        </button>
      </div>
      
      <div v-if="sidebarOpen" class="sidebar-content">
        <button class="btn btn-primary sidebar-btn" @click="handleNewWorkflow">
          + 新建工作流
        </button>
        
        <div class="thread-list">
          <div v-if="loadingThreads" class="loading-small">
            <div class="loading-spinner-small"></div>
          </div>
          
          <div v-else-if="threadList.length === 0" class="empty-state">
            暂无历史记录
          </div>
          
          <div 
            v-else
            v-for="thread in threadList" 
            :key="thread.thread_id"
            class="thread-item"
            :class="{ active: threadId === thread.thread_id }"
            @click="handleSwitchThread(thread.thread_id)"
          >
            <div class="thread-item-header">
              <span class="thread-status" :class="thread.is_completed ? 'completed' : 'in-progress'">
                {{ thread.is_completed ? '✓' : '●' }}
              </span>
              <span class="thread-title">{{ thread.topic_direction || '未命名' }}</span>
            </div>
            <div class="thread-item-meta">
              <span class="thread-topic">{{ thread.selected_topic || thread.status }}</span>
            </div>
            <button 
              class="thread-delete-btn" 
              @click.stop="handleDeleteThread(thread.thread_id)"
              title="删除"
            >
              ×
            </button>
          </div>
        </div>
        
        <button 
          v-if="threadList.length > 0"
          class="btn sidebar-btn refresh-btn" 
          @click="fetchThreadList"
          :disabled="loadingThreads"
        >
          刷新列表
        </button>
      </div>
    </div>

    <!-- 主内容区域 -->
    <div class="main-content">
      <div class="container" :class="{ 'container-agent': activeWorkspace === 'agent' }">
        <!-- 头部 -->
        <div class="header">
          <div class="header-top">
            <div>
              <h1>{{ activeWorkspace === 'agent' ? '运营智能助手' : 'AI 内容运营助手' }}</h1>
              <p>{{ activeWorkspace === 'agent' ? '把任务、经验、规则和数据反馈串成可复用运营流程' : '小红书内容运营工作流' }}</p>
            </div>
            <div class="user-info">
              <span class="username">{{ currentUsername }}</span>
              <button class="btn btn-logout" @click="handleLogout">退出登录</button>
            </div>
          </div>
        </div>

    <div class="workspace-tabs" role="tablist" aria-label="工作区切换">
      <button
        class="workspace-tab"
        :class="{ active: activeWorkspace === 'agent' }"
        role="tab"
        :aria-selected="activeWorkspace === 'agent'"
        @click="activeWorkspace = 'agent'"
      >
        智能运营台
      </button>
      <button
        class="workspace-tab"
        :class="{ active: activeWorkspace === 'workflow' }"
        role="tab"
        :aria-selected="activeWorkspace === 'workflow'"
        @click="activeWorkspace = 'workflow'"
      >
        内容工作流
      </button>
    </div>

    <!-- 工作流进度条 -->
    <div v-if="activeWorkspace === 'workflow'" class="card">
      <div class="workflow-steps">
        <div class="step" :class="{ active: currentStep === 0, completed: currentStep > 0 }">
          <div class="step-icon">1</div>
          <div class="step-title">输入主题</div>
        </div>
        <div class="step" :class="{ active: currentStep === 1, completed: currentStep > 1 }">
          <div class="step-icon">2</div>
          <div class="step-title">选择选题</div>
        </div>
        <div class="step" :class="{ active: currentStep === 2, completed: currentStep > 2 }">
          <div class="step-icon">3</div>
          <div class="step-title">审核文章</div>
        </div>
        <div class="step" :class="{ active: currentStep === 3, completed: currentStep > 3 }">
          <div class="step-icon">4</div>
          <div class="step-title">生成配图</div>
        </div>
        <div class="step" :class="{ active: currentStep === 4, completed: currentStep > 4 }">
          <div class="step-icon">✓</div>
          <div class="step-title">完成</div>
        </div>
      </div>
    </div>

    <!-- 消息提示 -->
    <div v-if="message" :class="['message', `message-${messageType}`]">
      {{ message }}
    </div>

    <!-- Enterprise Agent Workbench -->
    <div v-if="activeWorkspace === 'agent'" id="agent-workspace" class="workspace-panel workspace-panel-agent" role="tabpanel">
    <div class="card agent-workbench">
      <div class="agent-workbench-body">
      <AgentSidebar
        :agent-runs="agentRuns"
        :agent-runs-loading="agentRunsLoading"
        :agent-run="agentRun"
        :active-agent-section="activeAgentSection"
        :agent-management-sections="agentManagementSections"
        @new-thread="handleNewAgentThread"
        @select-run="handleSelectAgentRun"
        @select-section="val => activeAgentSection = val"
        @refresh-runs="loadAgentRuns"
      />
      <div class="agent-workbench-layout" :class="`agent-workbench-layout-${activeAgentSection}`">
        <div v-if="activeAgentSection === 'run'" class="agent-workbench-main agent-console-composer">
          <AgentThread
            :agent-run="agentRun"
            :agent-loading="agentLoading"
            :agent-task-window="agentTaskWindow"
            :agent-task-next-action="agentTaskNextAction"
            :agent-generated-image-url="agentGeneratedImageUrl"
            :agent-reject-reason="agentRejectReason"
            :agent-human-reply="agentHumanReply"
            :is-agent-run-terminal="isAgentRunTerminal"
            :get-agent-task-window-title="getAgentTaskWindowTitle"
            :get-agent-task-window-meta="getAgentTaskWindowMeta"
            :get-artifact-label="getArtifactLabel"
            :get-artifact-title="getArtifactTitle"
            @update:agent-reject-reason="val => agentRejectReason = val"
            @update:agent-human-reply="val => agentHumanReply = val"
            @run-draft="handleRunDraftFromTopic"
            @approve="handleAgentApproval('approve')"
            @reject="handleAgentApproval('reject')"
            @human-input="handleAgentHumanInput"
          />
          <AgentComposer
            :agent-input="agentInput"
            :agent-loading="agentLoading"
            :agent-permission-mode="agentPermissionMode"
            :agent-platform-mode="agentPlatformMode"
            :agent-use-published-skills="agentUsePublishedSkills"
            :agent-selected-tool-name="agentSelectedToolName"
            :show-agent-advanced-payload="showAgentAdvancedPayload"
            :show-agent-run-settings="showAgentRunSettings"
            :agent-tool-payload-text="agentToolPayloadText"
            :selected-campaign-id="selectedCampaignId"
            :selected-content-piece-id="selectedContentPieceId"
            :campaigns="campaigns"
            :content-pieces="contentPieces"
            :ops-loading="opsLoading"
            :get-permission-mode-label="getPermissionModeLabel"
            :get-agent-platform-label="getAgentPlatformLabel"
            @update:agent-input="val => agentInput = val"
            @submit="handleAgentRun"
            @cycle-permission="cycleAgentPermissionMode"
            @cycle-platform="cycleAgentPlatformMode"
            @cycle-tool="cycleAgentSelectedTool"
            @toggle-advanced="showAgentAdvancedPayload = !showAgentAdvancedPayload"
            @toggle-settings="showAgentRunSettings = !showAgentRunSettings"
            @update:tool-payload="val => agentToolPayloadText = val"
            @update:selected-campaign-id="val => selectedCampaignId = val"
            @update:selected-content-piece-id="val => selectedContentPieceId = val"
            @toggle-published-skills="agentUsePublishedSkills = !agentUsePublishedSkills"
            @refresh-tools="loadAgentTools"
          />
        </div>
        <div class="agent-tool-panel" :class="`agent-tool-panel-${activeAgentSection}`">
          <template v-if="activeAgentSection === 'tools'">
            <AgentToolPanel
              :agent-tools="agentTools"
              :mcp-presets="mcpPresets"
              :mcp-loading="mcpLoading"
              :mcp-servers="mcpServers"
              :mcp-tools="mcpTools"
              :selected-mcp-server-id="selectedMcpServerId"
              :mcp-form="mcpForm"
              @apply-mcp-preset="applyMcpPreset"
              @select-mcp-server="handleSelectMcpServer"
              @create-mcp-server="handleCreateMcpServer"
              @refresh-mcp-server="(id) => id != null ? handleRefreshMcpServer(id) : loadMcpServers()"
              @toggle-mcp-tool="handleToggleMcpTool"
              @update-mcp-env="updateMcpEnv"
            />
          </template>
          <template v-if="activeAgentSection === 'sources'">
            <AgentSourcesPanel
              :trend-source-loading="trendSourceLoading"
              :trend-sources="trendSources"
              :trend-source-form="trendSourceForm"
              @create-trend-source="handleCreateTrendSource"
              @toggle-trend-source="handleToggleTrendSource"
              @delete-trend-source="handleDeleteTrendSource"
              @refresh="loadTrendSources"
            />
          </template>
          <template v-if="activeAgentSection === 'feedback'">
            <AgentFeedbackPanel
              :ops-loading="opsLoading"
              :campaigns="campaigns"
              :content-pieces="contentPieces"
              :selected-campaign-id="selectedCampaignId"
              :selected-content-piece-id="selectedContentPieceId"
              :content-performance="contentPerformance"
              :campaign-form="campaignForm"
              :content-form="contentForm"
              :metric-form="metricForm"
              @update:selected-campaign-id="val => selectedCampaignId = val"
              @update:selected-content-piece-id="val => selectedContentPieceId = val"
              @create-campaign="handleCreateCampaign"
              @create-content-piece="handleCreateContentPiece"
              @create-metric-snapshot="handleCreateMetricSnapshot"
              @refresh="loadOperationsData"
            />
          </template>
          <template v-if="activeAgentSection === 'memory'">
            <AgentMemoryPanel
              :memory-loading="memoryLoading"
              :memory-candidates="memoryCandidates"
              :approved-memories="approvedMemories"
              :memory-scope-filter="memoryScopeFilter"
              :approved-memory-scope-filter="approvedMemoryScopeFilter"
              :memory-scope-filters="memoryScopeFilters"
              :filtered-memory-candidates="filteredMemoryCandidates"
              :filtered-approved-memories="filteredApprovedMemories"
              :grouped-memory-candidates="groupedMemoryCandidates"
              :grouped-approved-memories="groupedApprovedMemories"
              :memory-candidate-scope-counts="memoryCandidateScopeCounts"
              :approved-memory-scope-counts="approvedMemoryScopeCounts"
              @update:memory-scope-filter="val => memoryScopeFilter = val"
              @update:approved-memory-scope-filter="val => approvedMemoryScopeFilter = val"
              @approve-memory="handleApproveMemory"
              @reject-memory="handleRejectMemory"
              @expire-memory="handleExpireMemory"
              @refresh="loadMemories"
            />
          </template>
          <template v-if="activeAgentSection === 'growth'">
            <AgentGrowthPanel
              :evolution-loading="evolutionLoading"
              :approved-memories="approvedMemories"
              :actionable-evolution-candidates="actionableEvolutionCandidates"
              :evolution-impact="evolutionImpact"
              :evolution-impact-loading-id="evolutionImpactLoadingId"
              :evolution-lineage="evolutionLineage"
              :evolution-lineage-loading-id="evolutionLineageLoadingId"
              :evolution-experiment-loading-id="evolutionExperimentLoadingId"
              :evolution-experiment-start-loading-id="evolutionExperimentStartLoadingId"
              :evolution-experiment-review-loading-id="evolutionExperimentReviewLoadingId"
              :evolution-review-candidate-loading-id="evolutionReviewCandidateLoadingId"
              :get-lineage-node-title="getLineageNodeTitle"
              @load-evolution-candidates="loadEvolutionCandidates"
              @generate-evolution-candidates="handleGenerateEvolutionCandidates"
              @approve-evolution-candidate="handleApproveEvolutionCandidate"
              @reject-evolution-candidate="handleRejectEvolutionCandidate"
              @publish-evolution-candidate="handlePublishEvolutionCandidate"
              @load-evolution-impact="handleLoadEvolutionImpact"
              @load-evolution-lineage="handleLoadEvolutionLineage"
              @create-evolution-experiments="handleCreateEvolutionExperiments"
              @review-evolution-experiments="handleReviewEvolutionExperiments"
              @create-candidate-from-experiment-review="handleCreateCandidateFromExperimentReview"
              @start-evolution-experiment="(...args) => handleStartEvolutionExperiment(...args)"
              @select-run="handleSelectAgentRun"
              @lineage-node-click="handleLineageNodeClick"
            />
          </template>
          <template v-if="activeAgentSection === 'rules'">
            <AgentRulesPanel
              :skill-loading="skillLoading"
              :skills="skills"
              :selected-skill-id="selectedSkillId"
              :selected-skill="selectedSkill"
              :skill-versions="skillVersions"
              :skill-version-evaluation="skillVersionEvaluation"
              @load-skills="loadSkills"
              @select-skill="handleSelectSkill"
              @refresh-skill-versions="handleRefreshSkillVersions"
              @load-skill-version-evaluation="handleLoadSkillVersionEvaluation"
              @publish-skill-version="handlePublishSkillVersion"
              @generate-skill-evolution-candidate="handleGenerateSkillEvolutionCandidate"
            />
          </template>
      </div>

      <AgentRunDetails
        :agent-run="agentRun"
        :agent-run-report="agentRunReport"
        :agent-run-report-loading="agentRunReportLoading"
        :agent-run-ai-evaluation="agentRunAIEvaluation"
        :agent-run-ai-evaluation-loading="agentRunAIEvaluationLoading"
        :show-agent-run-details="showAgentRunDetails"
        :agent-tool-calls="agentToolCalls"
        :agent-events="agentEvents"
        :agent-loaded-memories="agentLoadedMemories"
        :agent-loaded-skill-rules="agentLoadedSkillRules"
        :agent-loaded-memory-count="agentLoadedMemoryCount"
        :agent-loaded-skill-count="agentLoadedSkillCount"
        :agent-memory-load-event="agentMemoryLoadEvent"
        :agent-skill-load-event="agentSkillLoadEvent"
        :agent-readable-result="agentReadableResult"
        :active-agent-section="activeAgentSection"
        :get-permission-mode-label="getPermissionModeLabel"
        @refresh-report="handleRefreshAgentRunReport"
        @ai-evaluate="handleAgentAIEvaluate"
      />
      </div>
      </div>
    </div>
    </div>

    <WorkflowPanel
      v-if="activeWorkspace === 'workflow'"
      :current-step="currentStep"
      :loading="loading"
      :thread-id="threadId"
      :workflow-status="workflowStatus"
      :interrupt-info="interruptInfo"
      :topic-direction="topicDirection"
      :generated-topics="generatedTopics"
      :selected-topic="selectedTopic"
      :streaming-topics-text="streamingTopicsText"
      :article-content="articleContent"
      :feedback="feedback"
      :image-urls="imageUrls"
      :visual-points="visualPoints"
      :node-metrics="nodeMetrics"
      :total-duration="totalDuration"
      :total-tokens="totalTokens"
      :stream-log-open="streamLogOpen"
      :stream-logs="streamLogs"
      :stream-log-list="streamLogList"
      :token-count="tokenCount"
      :update-count="updateCount"
      :format-log-data="formatLogData"
      @start="handleStart"
      @select-topic="handleSelectTopic"
      @approve="handleApprove"
      @reject="handleReject"
      @reset="handleReset"
      @update:topic-direction="val => topicDirection = val"
      @update:selected-topic="val => selectedTopic = val"
      @update:feedback="val => feedback = val"
      @toggle-stream-log="streamLogOpen = !streamLogOpen"
      @clear-stream-logs="clearStreamLogs"
    />
    </div>
  </div>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { useToast } from './composables/useToast'
import { useAuth } from './composables/useAuth'
import { useOperations } from './composables/useOperations'
import { useMemory } from './composables/useMemory'
import { useEvolution } from './composables/useEvolution'
import { useStreamLog } from './composables/useStreamLog'
import { useWorkflow } from './composables/useWorkflow'
import { useSkills } from './composables/useSkills'
import { useMcpServers } from './composables/useMcpServers'
import { useTrendSources } from './composables/useTrendSources'
import { useAgentRun } from './composables/useAgentRun'
import AgentThread from './components/AgentThread.vue'
import AgentComposer from './components/AgentComposer.vue'
import AgentSidebar from './components/AgentSidebar.vue'
import AgentToolPanel from './components/AgentToolPanel.vue'
import AgentSourcesPanel from './components/AgentSourcesPanel.vue'
import AgentFeedbackPanel from './components/AgentFeedbackPanel.vue'
import AgentMemoryPanel from './components/AgentMemoryPanel.vue'
import AgentGrowthPanel from './components/AgentGrowthPanel.vue'
import AgentRulesPanel from './components/AgentRulesPanel.vue'
import AgentRunDetails from './components/AgentRunDetails.vue'
import WorkflowPanel from './components/WorkflowPanel.vue'
import {
  formatReadableAgentResult,
  formatResultLine,
  isGenericAgentFinalOutput,
  getToolDecisionReason,
  getToolPurposeText,
  getToolDecisionText,
  getToolReasoningSummary,
  getToolThreadText,
  getToolThreadItems,
  getToolInputSummary,
  getToolOutputSummary,
  formatHistorySearchSummary,
  formatAssetLookupSummary,
  formatPersistedContentSummary,
  formatPerformanceSignal,
  getContentPerformanceHint,
  summarizeText,
  summarizeObject,
  normalizeAgentImageUrl,
  extractImageUrlFromText,
  formatAgentPayload,
  getToolDisplayName,
  getToolDescription,
  getToolSourceLabel,
  getMcpTransportLabel,
  getMcpConnectionTarget,
  getMcpToolDescription,
  getRunStatusLabel,
  getConnectionStatusLabel,
  getRiskLabel,
  getCandidateStatusLabel,
  formatRate,
  formatScore,
  formatInteger,
  formatDuration,
  formatReportDuration,
  getSkillStatusLabel,
  getPriorityLabel,
  formatSkillVersionLabel,
  getSkillDisplayTitle,
  getSkillKeyLabel,
  getSkillDescription,
  getSkillRuleSummary,
  getSkillAllowedToolsText,
  getSkillVersionStatusHint,
  getSkillEvaluationHint,
  getConfidenceLabel,
  getMemoryTypeLabel,
  getMemorySourceLabel,
  getMemoryConfidenceLevel,
  getMemoryConfidenceText,
  getMemorySummary,
  getMemoryReviewHint,
  getMemoryScopeType,
  getMemoryScopeLabel,
  getMemoryScopeOrder,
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
  shortId,
  formatEventTime,
  formatDateTime,
  getNodeDisplayName
} from './utils/formatters.js'

// ============== 认证 & 消息 ==============
const { message, messageType, showMessage } = useToast()

function onLogoutReset() {
  handleReset()
  threadList.value = []
}
const { isLoggedIn, isLoginMode, authLoading, authError, currentUsername, authForm, handleAuth, handleLogout } = useAuth(onLogoutReset)

// ============== 记忆管理 ==============
const {
  memoryLoading,
  memories,
  memoryScopeFilter,
  approvedMemoryScopeFilter,
  memoryScopeFilters,
  memoryCandidates,
  approvedMemories,
  memoryCandidateScopeCounts,
  approvedMemoryScopeCounts,
  filteredMemoryCandidates,
  filteredApprovedMemories,
  groupedMemoryCandidates,
  groupedApprovedMemories,
  countMemoriesByScope,
  groupMemoriesByScope,
  loadMemories,
  handleApproveMemory,
  handleRejectMemory,
  handleExpireMemory
} = useMemory({ showMessage })

// ============== 运营数据 ==============
const {
  opsLoading,
  campaigns,
  contentPieces,
  selectedCampaignId,
  selectedContentPieceId,
  contentPerformance,
  campaignForm,
  contentForm,
  metricForm,
  loadOperationsData,
  loadContentPerformance,
  handleCreateCampaign,
  handleCreateContentPiece,
  handleCreateMetricSnapshot
} = useOperations({
  showMessage,
  getAgentRunId: () => agentRun.value?.id || null,
  loadMemoriesCallback: loadMemories
})

// ============== 流式日志 ==============
const {
  streamLogOpen,
  streamLogs,
  streamLogList,
  tokenCount,
  updateCount,
  addStreamLog,
  getLogMessage,
  formatLogData,
  clearStreamLogs
} = useStreamLog()

// ============== 内容工作流 ==============
const {
  currentStep,
  loading,
  threadId,
  workflowStatus,
  interruptInfo,
  topicDirection,
  generatedTopics,
  selectedTopic,
  streamingTopicsText,
  articleContent,
  feedback,
  imageUrls,
  visualPoints,
  nodeMetrics,
  sidebarOpen,
  loadingThreads,
  threadList,
  totalDuration,
  totalTokens,
  handleStart,
  handleSelectTopic,
  handleApprove,
  handleReject,
  handleReset: workflowReset,
  handleNewWorkflow: workflowNewWorkflow,
  fetchThreadList,
  handleSwitchThread: workflowSwitchThread,
  handleDeleteThread,
  determineCurrentStep
} = useWorkflow({ showMessage, addStreamLog })

// ============== 运营规则 (before useEvolution to resolve circular dep) ==============
const evolutionBridge = { loadEvolutionCandidates: null }
const {
  skillLoading,
  skills,
  selectedSkillId,
  skillVersions,
  skillVersionEvaluation,
  selectedSkill,
  loadSkills,
  loadSkillVersionsForSelected,
  handleSelectSkill,
  handleRefreshSkillVersions,
  handleLoadSkillVersionEvaluation,
  handleGenerateSkillEvolutionCandidate,
  handlePublishSkillVersion
} = useSkills({
  showMessage,
  loadEvolutionCandidates: (...args) => evolutionBridge.loadEvolutionCandidates?.(...args)
})

// ============== Agent 运行核心 (before useEvolution to provide loadAgentRuns/loadAgentRunDetails) ==============
const agentRunBridge = { loadEvolutionCandidates: null }
const {
  agentInput,
  agentLoading,
  agentRun,
  agentTools,
  agentEvents,
  agentRejectReason,
  agentHumanReply,
  agentRuns,
  agentRunsLoading,
  agentToolCalls,
  agentRunReport,
  agentRunReportLoading,
  agentRunAIEvaluation,
  agentRunAIEvaluationLoading,
  agentPermissionMode,
  agentUsePublishedSkills,
  agentPlatformMode,
  agentSelectedToolName,
  agentToolPayloadText,
  showAgentAdvancedPayload,
  showAgentRunDetails,
  showAgentRunSettings,
  activeAgentSection,
  agentPermissionModes,
  agentPlatformModes,
  agentMemoryLoadEvent,
  agentSkillLoadEvent,
  agentLoadedMemories,
  agentLoadedSkillRules,
  agentLoadedMemoryCount,
  agentLoadedSkillCount,
  primaryAgentToolCall,
  agentReadableResult,
  agentTaskWindow,
  agentTaskNextAction,
  agentThreadMessages,
  agentCostUsage,
  agentCostBudget,
  agentModelRouteSummary,
  agentCostSummaryItems,
  agentBudgetStopText,
  agentGeneratedImageUrl,
  agentResultTopics,
  agentDraftContent,
  agentVisualPoints,
  handleAgentRun,
  parseAgentToolPayload,
  refreshAgentRunArtifacts,
  isAgentRunTerminal,
  refreshAgentRunStreamState,
  upsertAgentEvent,
  upsertOptimisticToolCall,
  startAgentTypewriter,
  stopAgentTypewriter,
  refreshAgentRunSnapshot,
  finalizeAgentRunStream,
  startAgentRunEventStream,
  stopAgentRunEventStream,
  startAgentRunPolling,
  stopAgentRunPolling,
  resetExplicitAgentTool,
  handleNewAgentThread,
  handleSelectAgentRun,
  handleRunDraftFromTopic,
  handleRunVisualFromDraft,
  handleRunImageFromVisualPoints,
  handleRefreshAgentRunReport,
  handleAgentAIEvaluate,
  handleAgentApproval,
  handleAgentHumanInput,
  getAgentRunStatusHint,
  getAgentRunNextActionHint,
  getAgentRunContextText,
  getAgentRunMessage,
  getAgentRunMessageType,
  getBudgetProfileLabel,
  cycleAgentPermissionMode,
  cycleAgentSelectedTool,
  cycleAgentPlatformMode,
  getAgentPlatformLabel,
  getCurrentAgentPlatformLabel,
  getCurrentAgentPlatformValue,
  getPermissionModeLabel,
  getArtifactLabel,
  getArtifactTitle,
  getCurrentAgentArtifact,
  buildAgentTraceItems,
  getLatestAgentArtifact,
  getDisplayedAgentFinalText,
  getAgentTaskWindowTitle,
  getAgentTaskWindowMeta,
  getLineageNodeTitle,
  handleLineageNodeClick,
  loadAgentTools,
  loadAgentRuns,
  loadAgentRunDetails,
} = useAgentRun({
  showMessage,
  selectedCampaignId,
  selectedContentPieceId,
  loadMemories,
  loadSkills,
  loadEvolutionCandidates: (...args) => agentRunBridge.loadEvolutionCandidates?.(...args),
})

// ============== MCP 外部能力 ==============
const {
  mcpLoading,
  mcpPresets,
  mcpServers,
  mcpTools,
  selectedMcpServerId,
  mcpForm,
  loadMcpPresets,
  loadMcpServers,
  loadMcpTools,
  applyMcpPreset,
  updateMcpEnv,
  handleCreateMcpServer,
  handleSelectMcpServer,
  handleRefreshMcpServer,
  handleToggleMcpTool
} = useMcpServers({ showMessage, loadAgentTools })

// ============== 趋势/资料来源 ==============
const {
  trendSourceLoading,
  trendSources,
  trendSourceForm,
  loadTrendSources,
  handleCreateTrendSource,
  handleToggleTrendSource,
  handleDeleteTrendSource
} = useTrendSources({ showMessage })

// ============== 进化策略 ==============
const {
  evolutionLoading,
  evolutionCandidates,
  evolutionImpact,
  evolutionImpactLoadingId,
  evolutionLineage,
  evolutionLineageLoadingId,
  evolutionExperimentLoadingId,
  evolutionExperimentStartLoadingId,
  evolutionExperimentReviewLoadingId,
  evolutionReviewCandidateLoadingId,
  actionableEvolutionCandidates,
  loadEvolutionCandidates,
  handleLoadEvolutionImpact,
  handleLoadEvolutionLineage,
  handleCreateEvolutionExperiments,
  handleStartEvolutionExperiment,
  handleReviewEvolutionExperiments,
  handleCreateCandidateFromExperimentReview,
  handleGenerateEvolutionCandidates,
  handleApproveEvolutionCandidate,
  handleRejectEvolutionCandidate,
  handlePublishEvolutionCandidate
} = useEvolution({
  showMessage,
  loadAgentRuns,
  loadAgentRunDetails,
  loadSkills
})
agentRunBridge.loadEvolutionCandidates = loadEvolutionCandidates

// ============== Agent Management Sections (depends on evolution/mcp/skills) ==============
const agentManagementSections = computed(() => [
  {
    value: 'feedback',
    label: '运营反馈',
    count: contentPieces.value.length
  },
  {
    value: 'memory',
    label: '经验沉淀',
    count: memoryCandidates.value.length
  },
  {
    value: 'growth',
    label: '优化策略',
    count: actionableEvolutionCandidates.value.length
  },
  {
    value: 'rules',
    label: '运营规则',
    count: skills.value.length
  },
  {
    value: 'sources',
    label: '数据来源',
    count: trendSources.value.filter(source => source.status === 'active').length
  },
  {
    value: 'tools',
    label: '能力连接',
    count: agentTools.value.length + mcpServers.value.length
  }
])

// 登录后获取历史记录
watch(isLoggedIn, (newVal) => {
  if (newVal) {
    fetchThreadList()
    loadAgentTools()
    loadAgentRuns()
    loadMcpPresets()
    loadMcpServers()
    loadTrendSources()
    loadOperationsData()
    loadMemories()
    loadEvolutionCandidates()
    loadSkills()
  }
})

// 状态
const activeWorkspace = ref('agent')

// Workflow wrapper functions: add workspace switching + stream log cleanup
function handleReset() {
  workflowReset()
  clearStreamLogs()
}

function handleNewWorkflow() {
  activeWorkspace.value = 'workflow'
  workflowNewWorkflow()
  clearStreamLogs()
}

async function handleSwitchThread(targetThreadId) {
  activeWorkspace.value = 'workflow'
  clearStreamLogs()
  await workflowSwitchThread(targetThreadId)
}
</script>
