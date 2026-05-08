import { ref, computed, watch, nextTick, onUnmounted } from 'vue'
import {
  createAgentRunAsync,
  listAgentRuns,
  getAgentRun,
  getAgentRunReport,
  aiEvaluateAgentRun,
  resumeAgentRun,
  fetchAgentRunEvents,
  streamAgentRunEvents,
  listAgentRunToolCalls,
  listAgentTools
} from '../api.js'
import {
  formatReadableAgentResult,
  normalizeAgentImageUrl,
  extractImageUrlFromText,
  getToolDisplayName,
  getRunStatusLabel,
  shortId,
} from '../utils/formatters.js'

export function useAgentRun({
  showMessage,
  selectedCampaignId,
  selectedContentPieceId,
  loadMemories,
  loadSkills,
  loadEvolutionCandidates,
}) {
  // ============== Refs ==============
  const agentInput = ref('')
  const agentLoading = ref(false)
  const agentRun = ref(null)
  const agentTools = ref([])
  const agentEvents = ref([])
  const agentRejectReason = ref('')
  const agentHumanReply = ref('')
  const agentRuns = ref([])
  const agentRunsLoading = ref(false)
  const agentToolCalls = ref([])
  const agentRunReport = ref(null)
  const agentRunReportLoading = ref(false)
  const agentRunAIEvaluation = ref(null)
  const agentRunAIEvaluationLoading = ref(false)
  const agentRunPollingTimer = ref(null)
  const agentRunEventAbortController = ref(null)
  const agentRunFinalizedId = ref('')
  const agentTypewriterTimer = ref(null)
  const agentTypewriterRunId = ref('')
  const agentTypewriterSource = ref('')
  const agentTypewriterText = ref('')
  const agentPermissionMode = ref('full_access')
  const agentUsePublishedSkills = ref(false)
  const agentPlatformMode = ref('auto')
  const agentSelectedToolName = ref('')
  const agentToolPayloadText = ref('{}')
  const showAgentAdvancedPayload = ref(false)
  const showAgentRunDetails = ref(false)
  const showAgentRunSettings = ref(false)

  // ============== Constants ==============
  const agentPermissionModes = [
    {
      value: 'full_access',
      label: '完全访问',
      description: '已启用能力自动执行，全量记录'
    },
    {
      value: 'default',
      label: '默认权限',
      description: '低风险自动执行，中高风险人工确认'
    },
    {
      value: 'auto_review',
      label: '自动审查',
      description: '低/中风险自动审查后执行，高风险确认'
    },
  ]

  const agentPlatformModes = [
    { value: 'auto', label: '自动识别', instruction: '' },
    { value: 'xiaohongshu', label: '小红书', instruction: '平台要求：小红书。请使用小红书内容语气、标题风格和图文节奏。' },
    { value: 'wechat_official_account', label: '公众号', instruction: '平台要求：微信公众号。请使用公众号文章选题风格，强调深度阅读、方法论、案例、避坑、指南和转发收藏价值，不要套小红书口吻。' },
    { value: 'douyin', label: '抖音', instruction: '平台要求：抖音。请优先考虑短视频选题、前三秒钩子、脚本节奏和评论互动点。' },
    { value: 'shipinhao', label: '视频号', instruction: '平台要求：视频号。请优先考虑私域传播、信任背书、案例讲述和转化路径。' },
  ]

  // ============== Watch ==============
  watch(
    () => agentRun.value?.id && agentRun.value?.status,
    () => {
      const run = agentRun.value
      if (!run || isAgentRunTerminal(run.status)) return
      if (agentRunPollingTimer.value || agentRunEventAbortController.value) return
      startAgentRunPolling(run.id)
    },
    { immediate: true }
  )

  watch(agentSelectedToolName, () => {
    showAgentAdvancedPayload.value = false
    agentToolPayloadText.value = '{}'
  })

  // 网络离线/恢复：暂停/恢复轮询
  const handleOffline = () => {
    stopAgentRunPolling()
    stopAgentRunEventStream()
  }
  const handleOnline = () => {
    const run = agentRun.value
    if (run && !isAgentRunTerminal(run.status) && agentLoading.value) {
      startAgentRunPolling(run.id)
    }
  }
  window.addEventListener('offline', handleOffline)
  window.addEventListener('online', handleOnline)

  onUnmounted(() => {
    stopAgentRunPolling()
    stopAgentRunEventStream()
    stopAgentTypewriter()
    window.removeEventListener('offline', handleOffline)
    window.removeEventListener('online', handleOnline)
  })

  // ============== Computed ==============
  const activeAgentSection = ref('run')

  const agentMemoryLoadEvent = computed(() => {
    return [...agentEvents.value].reverse().find(event => event.type === 'memory_loaded') || null
  })

  const agentSkillLoadEvent = computed(() => {
    return [...agentEvents.value].reverse().find(event => event.type === 'skills_loaded') || null
  })

  const agentLoadedMemories = computed(() => {
    const memoryContext = agentMemoryLoadEvent.value?.payload?.memory_context
    return Array.isArray(memoryContext) ? memoryContext.filter(Boolean) : []
  })

  const agentLoadedSkillRules = computed(() => {
    const skillContext = agentSkillLoadEvent.value?.payload?.skill_context
    return Array.isArray(skillContext) ? skillContext.filter(Boolean) : []
  })

  const agentLoadedMemoryCount = computed(() => {
    const count = Number(agentMemoryLoadEvent.value?.payload?.count)
    return Number.isFinite(count) ? count : agentLoadedMemories.value.length
  })

  const agentLoadedSkillCount = computed(() => {
    const count = Number(agentSkillLoadEvent.value?.payload?.count)
    return Number.isFinite(count) ? count : agentLoadedSkillRules.value.length
  })

  const primaryAgentToolCall = computed(() => {
    return [...agentToolCalls.value].reverse().find(call => {
      return call.status === 'success' && call.output_payload && Object.keys(call.output_payload).length > 0
    }) || null
  })

  const agentReadableResult = computed(() => {
    return formatReadableAgentResult(agentRun.value, primaryAgentToolCall.value)
  })

  const agentTaskWindow = computed(() => {
    if (!agentRun.value) {
      return {
        traceItems: [],
        streamingText: '',
        streamingTitle: '',
        artifact: null,
        finalText: '',
      }
    }
    const runId = agentRun.value.id
    const activeCall = [...agentToolCalls.value].reverse().find(call => call.status === 'running' && call.streaming_text)
    const artifact = getLatestAgentArtifact()
    const responseEvent = [...agentEvents.value].reverse().find(e => e.type === 'response_created')
    const finalText = responseEvent?.payload?.final_output || agentRun.value.final_output || ''
    return {
      traceItems: buildAgentTraceItems(),
      streamingText: activeCall?.streaming_text || '',
      streamingTitle: activeCall ? getToolDisplayName(activeCall.tool_name) : '',
      artifact,
      finalText: finalText ? getDisplayedAgentFinalText(runId, finalText) : '',
    }
  })

  const agentTaskNextAction = computed(() => {
    if (!agentRun.value || agentLoading.value) return null
    if (agentResultTopics.value.length) {
      return null
    }
    if (agentDraftContent.value) {
      return {
        title: '下一步：基于草稿生成视觉要点',
        label: '生成视觉要点',
        handler: handleRunVisualFromDraft,
      }
    }
    if (agentVisualPoints.value.length) {
      return {
        title: '下一步：根据视觉要点生成配图',
        label: '生成配图',
        handler: handleRunImageFromVisualPoints,
      }
    }
    return null
  })

  // 增量维护 toolArtifacts，避免每次 computed 遍历全部事件
  const toolArtifacts = ref({})
  let _lastArtifactIndex = 0
  watch(agentEvents, (events) => {
    for (let i = _lastArtifactIndex; i < events.length; i++) {
      const e = events[i]
      if (e.type === 'tool_finished' && e.payload?.artifact) {
        toolArtifacts.value = { ...toolArtifacts.value, [e.payload.tool_name]: e.payload.artifact }
      }
    }
    _lastArtifactIndex = events.length
  }, { deep: false })

  const agentThreadMessages = computed(() => {
    if (!agentRun.value) return []
    const runId = agentRun.value.id
    const messages = [
      {
        id: `user-${runId}`,
        role: 'user',
        avatar: '你',
        title: '运营任务',
        meta: getRunStatusLabel(agentRun.value.status),
        text: agentRun.value.input_text,
        kind: 'user'
      }
    ]

    const isTerminal = isAgentRunTerminal(agentRun.value.status)
    const traceItems = buildAgentTraceItems()
    if (traceItems.length) {
      messages.push({
        id: `trace-${runId}`,
        role: 'agent',
        avatar: 'AI',
        title: isTerminal ? '执行轨迹' : '正在思考与执行',
        meta: isTerminal ? '已自动收起' : '实时更新',
        text: isTerminal ? '过程已完成，展开可查看调用了哪些能力。' : '我会把可审计的决策摘要和能力调用过程持续写在这里。',
        items: traceItems,
        kind: 'trace',
        collapsed: isTerminal
      })
    }

    const activeCall = [...agentToolCalls.value].reverse().find(call => call.status === 'running' && call.streaming_text)
    if (activeCall) {
      messages.push({
        id: `stream-${activeCall.id}`,
        role: 'agent',
        avatar: 'AI',
        title: getToolDisplayName(activeCall.tool_name),
        meta: '实时生成中',
        text: activeCall.streaming_text,
        kind: 'stream',
        running: true
      })
    }

    const latestArtifact = getLatestAgentArtifact(toolArtifacts.value)
    if (latestArtifact) {
      messages.push({
        id: `artifact-${runId}-${latestArtifact.type}`,
        role: 'agent',
        avatar: 'AI',
        title: getArtifactLabel(latestArtifact.type),
        meta: getArtifactTitle(latestArtifact),
        text: '',
        kind: 'artifact',
        artifact: latestArtifact
      })
    }

    const responseEvent = [...agentEvents.value].reverse().find(e => e.type === 'response_created')
    const finalText = responseEvent?.payload?.final_output || agentRun.value.final_output || ''
    if (finalText) {
      messages.push({
        id: `result-${runId}`,
        role: 'agent',
        avatar: 'AI',
        title: '最终答复',
        meta: getAgentRunNextActionHint(agentRun.value),
        text: getDisplayedAgentFinalText(runId, finalText),
        kind: 'result'
      })
    } else if (!isAgentRunTerminal(agentRun.value.status) && (agentRun.value.status === 'queued' || agentRun.value.status === 'running' || agentLoading.value)) {
      messages.push({
        id: `running-${runId}`,
        role: 'agent',
        avatar: 'AI',
        title: '正在推进',
        meta: getRunStatusLabel(agentRun.value.status),
        text: '我正在按计划调用能力、记录过程，并会把阶段结果继续写回这条任务线程。',
        kind: 'running'
      })
    } else if (agentRun.value.status === 'waiting_user_input' || agentRun.value.status === 'approval_required') {
      messages.push({
        id: `pending-${runId}`,
        role: 'agent',
        avatar: 'AI',
        title: '需要你处理',
        meta: getRunStatusLabel(agentRun.value.status),
        text: getAgentRunStatusHint(agentRun.value),
        kind: 'pending'
      })
    }

    return messages
  })

  const agentCostUsage = computed(() => agentRun.value?.metadata?.cost_usage || {})

  const agentCostBudget = computed(() => agentRun.value?.metadata?.cost_budget || {})

  const agentModelRouteSummary = computed(() => {
    const route = agentRun.value?.metadata?.model_route || {}
    const fast = route.fast || {}
    const pro = route.pro || route.standard || {}
    if (!fast.model && !pro.model) return ''
    const provider = fast.provider || pro.provider || '模型'
    const fastModel = fast.model || '-'
    const proModel = pro.model || '-'
    return `${provider}: ${fastModel} / ${proModel}`
  })

  const agentCostSummaryItems = computed(() => {
    if (!agentRun.value) return []
    const usage = agentCostUsage.value
    const budget = agentCostBudget.value
    const llmCalls = Number(usage.llm_calls || 0)
    const maxLlmCalls = Number(budget.max_llm_calls || 0)
    const toolCalls = Number(usage.tool_calls || 0)
    const maxToolCalls = Number(budget.max_tool_calls || 0)
    const loopCount = Number(agentRun.value?.metadata?.tool_loop_count || toolCalls || 0)
    return [
      { label: '推理模式', value: getBudgetProfileLabel(agentRun.value?.metadata?.budget_profile) },
      { label: '模型路由', value: agentModelRouteSummary.value || '-' },
      { label: '模型调用', value: maxLlmCalls ? `${llmCalls}/${maxLlmCalls}` : `${llmCalls}` },
      { label: '能力调用', value: maxToolCalls ? `${loopCount}/${maxToolCalls}` : `${loopCount}` },
      { label: '预算状态', value: usage.budget_exceeded ? '已停止' : '正常' }
    ]
  })

  const agentBudgetStopText = computed(() => {
    if (!agentCostUsage.value?.budget_exceeded) return ''
    return String(agentCostUsage.value.stop_reason || '已按成本预算停止继续推理，当前结果已保留。')
  })

  const agentGeneratedImageUrl = computed(() => {
    const call = primaryAgentToolCall.value
    if (call?.tool_name === 'content.generate_image') {
      return normalizeAgentImageUrl(call.output_payload?.url)
    }
    return extractImageUrlFromText(agentReadableResult.value)
  })

  const agentResultTopics = computed(() => {
    const call = primaryAgentToolCall.value
    if (call?.tool_name !== 'content.plan_topics') return []
    const topics = call.output_payload?.topics
    return Array.isArray(topics) ? topics.filter(Boolean) : []
  })

  const agentDraftContent = computed(() => {
    const call = primaryAgentToolCall.value
    if (call?.tool_name !== 'content.write_draft') return ''
    return String(call.output_payload?.article_content || '').trim()
  })

  const agentVisualPoints = computed(() => {
    const call = primaryAgentToolCall.value
    if (call?.tool_name !== 'content.extract_visual_payload') return []
    const points = call.output_payload?.visual_points
    return Array.isArray(points) ? points.filter(Boolean) : []
  })

  // ============== Functions ==============

  function getAgentTaskWindowTitle() {
    if (!agentRun.value) return '任务窗口'
    if (isAgentRunTerminal(agentRun.value.status)) return '任务结果'
    return '任务执行中'
  }

  function getAgentTaskWindowMeta() {
    if (!agentRun.value) return ''
    if (isAgentRunTerminal(agentRun.value.status)) return getAgentRunNextActionHint(agentRun.value)
    return '过程与结果会在这个窗口内更新'
  }

  function buildAgentTraceItems() {
    const items = []
    if (agentRun.value?.plan?.length) {
      items.push(...agentRun.value.plan.slice(0, 4).map(step => `计划：${step}`))
    }
    for (const event of agentEvents.value) {
      if (event.type === 'tool_call_decided' && event.payload?.reasoning_summary) {
        const toolName = event.payload.tool_name || ''
        items.push(`思考：${event.payload.reasoning_summary}${toolName ? `（准备调用：${getToolDisplayName(toolName)}）` : ''}`)
      } else if (event.type === 'tool_started') {
        items.push(`开始：${getToolDisplayName(event.payload?.tool_name)}。`)
      } else if (event.type === 'tool_finished') {
        items.push(`完成：${getToolDisplayName(event.payload?.tool_name)}。`)
      } else if (event.type === 'task_satisfied') {
        items.push(`判断：${event.payload?.reasoning_summary || event.message}`)
      }
    }
    return items.slice(-12)
  }

  function getLatestAgentArtifact(toolArtifacts = {}) {
    const finishedEvents = [...agentEvents.value].reverse().filter(event => event.type === 'tool_finished')
    for (const event of finishedEvents) {
      const artifact = event.payload?.artifact || toolArtifacts[event.payload?.tool_name]
      if (artifact) return artifact
    }
    return null
  }

  function getDisplayedAgentFinalText(runId, source) {
    if (!source) return ''
    if (!isAgentRunTerminal(agentRun.value?.status)) return source
    if (agentTypewriterRunId.value === runId && agentTypewriterSource.value === source) {
      return agentTypewriterText.value
    }
    return source
  }

  function getArtifactLabel(type) {
    const labels = { trend_reference: '趋势参考', topics: '选题', draft: '草稿', visual_brief: '视觉要点', image: '配图' }
    return labels[type] || '产出'
  }

  function getArtifactTitle(artifact) {
    if (!artifact) return ''
    if (artifact.type === 'trend_reference' && artifact.items?.length) return `${artifact.items.length} 条热点参考`
    if (artifact.type === 'topics' && artifact.items?.length) return `${artifact.items.length} 个候选选题`
    if (artifact.type === 'draft') return '内容草稿'
    if (artifact.type === 'visual_brief' && artifact.items?.length) return `${artifact.items.length} 条视觉要点`
    if (artifact.type === 'image') return '生成配图'
    return '产出'
  }

  function getCurrentAgentArtifact() {
    const toolName = primaryAgentToolCall.value?.tool_name || ''
    if (toolName === 'content.plan_topics' && agentResultTopics.value.length) {
      return { type: 'topics', label: '选题 Artifact', title: `${agentResultTopics.value.length} 个候选选题` }
    }
    if (toolName === 'content.write_draft' && agentDraftContent.value) {
      return { type: 'draft', label: '草稿 Artifact', title: '内容草稿' }
    }
    if (toolName === 'content.extract_visual_payload' && agentVisualPoints.value.length) {
      return { type: 'visual', label: '视觉 brief Artifact', title: `${agentVisualPoints.value.length} 条视觉要点` }
    }
    if (toolName === 'content.generate_image' && agentGeneratedImageUrl.value) {
      return { type: 'image', label: '图片 Artifact', title: '生成配图' }
    }
    return null
  }

  function getAgentRunStatusHint(run) {
    const status = run?.status
    if (status === 'queued') return '任务已进入队列，Agent 正在启动执行。'
    if (status === 'approval_required') return '有能力调用需要你确认，确认后任务会继续执行。'
    if (status === 'waiting_user_input') return 'Agent 缺少关键信息，补充后可以继续。'
    if (status === 'completed') return '任务已完成，结果和调用过程已记录。'
    if (status === 'completed_with_budget_stop') return '任务已阶段性完成，因为预算或轮次上限停止。'
    if (status === 'running') return '任务正在执行，稍后刷新可查看最新结果。'
    if (status === 'failed') return '任务失败，可以查看复盘与审计定位原因。'
    if (status === 'rejected') return '任务已被拒绝或中止。'
    return '任务已创建，等待系统处理。'
  }

  function getAgentRunNextActionHint(run) {
    const status = run?.status
    if (status === 'approval_required') return '确认继续或拒绝本次能力调用。'
    if (status === 'waiting_user_input') return '补充业务场景、目标人群或约束条件。'
    if (agentResultTopics.value.length) return '选择一个题目继续生成草稿。'
    if (agentDraftContent.value) return '基于草稿生成视觉要点。'
    if (agentVisualPoints.value.length) return '基于视觉要点生成配图。'
    if (status === 'completed' || status === 'completed_with_budget_stop') return '查看结果，必要时进入复盘或录入指标。'
    if (status === 'failed') return '查看复盘与审计，必要时重新发起任务。'
    return '等待任务更新。'
  }

  function getAgentRunContextText(run) {
    const metadata = run?.metadata || {}
    const pieces = []
    const campaignId = run?.operations_context?.campaign_id || metadata.campaign_id
    const contentPieceId = run?.operations_context?.content_piece_id || metadata.content_piece_id
    if (campaignId) pieces.push(`已关联活动 ${shortId(campaignId)}`)
    if (contentPieceId) pieces.push(`已关联内容 ${shortId(contentPieceId)}`)
    if (metadata.use_published_skills) pieces.push('已启用运营规则')
    const permission = run?.permission_mode || metadata.permission_mode
    if (permission) pieces.push(`权限：${getPermissionModeLabel(permission)}`)
    return pieces.join(' · ')
  }

  async function loadAgentTools() {
    try {
      agentTools.value = await listAgentTools()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载可用能力失败', 'error')
    }
  }

  async function loadAgentRuns() {
    agentRunsLoading.value = true
    try {
      agentRuns.value = await listAgentRuns()
      if (mergeCurrentAgentRunFromList()) {
        await refreshAgentRunArtifacts(agentRun.value.id)
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载任务失败', 'error')
    } finally {
      agentRunsLoading.value = false
    }
  }

  function mergeCurrentAgentRunFromList() {
    const current = agentRun.value
    if (!current?.id) return false
    const snapshot = agentRuns.value.find(run => run.id === current.id)
    if (!snapshot || !isAgentRunTerminal(snapshot.status)) return false

    agentRun.value = {
      ...current,
      ...snapshot,
      plan: snapshot.plan?.length ? snapshot.plan : (current.plan || []),
      final_output: snapshot.final_output || current.final_output || '',
      metadata: {
        ...(current.metadata || {}),
        ...(snapshot.metadata || {})
      }
    }
    agentLoading.value = false
    stopAgentRunEventStream()
    stopAgentRunPolling()
    return true
  }

  async function loadAgentRunDetails(runId) {
    stopAgentRunPolling()
    stopAgentRunEventStream()
    stopAgentTypewriter()
    agentRunReport.value = null
    agentRunAIEvaluation.value = null
    agentRunReportLoading.value = true
    try {
      const [run, events, toolCalls, report] = await Promise.all([
        getAgentRun(runId),
        fetchAgentRunEvents(runId),
        listAgentRunToolCalls(runId),
        getAgentRunReport(runId)
      ])
      agentRun.value = run
      agentEvents.value = events
      agentToolCalls.value = toolCalls
      agentRunReport.value = report
    } finally {
      agentRunReportLoading.value = false
    }
  }

  async function handleAgentRun() {
    if (!agentInput.value.trim()) return
    agentLoading.value = true
    stopAgentRunPolling()
    stopAgentRunEventStream()
    const explicitToolName = agentSelectedToolName.value
    showAgentRunDetails.value = false
    agentRun.value = null
    agentRunFinalizedId.value = ''
    agentEvents.value = []
    agentToolCalls.value = []
    agentRunReport.value = null
    agentRunAIEvaluation.value = null
    toolArtifacts.value = {}
    _lastArtifactIndex = 0
    try {
      const metadata = {
        permission_mode: agentPermissionMode.value,
        use_published_skills: agentUsePublishedSkills.value,
        platform: agentPlatformMode.value
      }
      if (showAgentRunSettings.value && selectedCampaignId.value) {
        metadata.campaign_id = selectedCampaignId.value
      }
      if (showAgentRunSettings.value && selectedContentPieceId.value) {
        metadata.content_piece_id = selectedContentPieceId.value
      }
      if (agentSelectedToolName.value) {
        metadata.tool_name = agentSelectedToolName.value
        metadata.tool_payload = parseAgentToolPayload()
      }
      agentRun.value = await createAgentRunAsync(agentInput.value, metadata)
      agentEvents.value = [{
        id: `local-start-${agentRun.value.id}`,
        type: 'run_queued',
        message: '任务已创建，Agent 正在启动。',
        payload: {},
        sequence: 0,
        created_at: new Date().toISOString()
      }]
      startAgentRunEventStream(agentRun.value.id, { resetExplicitTool: Boolean(explicitToolName) })
      if (explicitToolName) {
        showMessage('任务已启动，正在按指定能力执行', 'info')
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '任务执行失败', 'error')
      agentLoading.value = false
    } finally {
    }
  }

  function parseAgentToolPayload() {
    try {
      const parsed = JSON.parse(agentToolPayloadText.value || '{}')
      if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
        throw new Error('高级参数必须是 JSON object')
      }
      return parsed
    } catch (error) {
      throw new Error(`高级参数 JSON 无效：${error.message}`)
    }
  }

  async function refreshAgentRunArtifacts(runId) {
    try {
      const [events, toolCalls, report] = await Promise.all([
        fetchAgentRunEvents(runId),
        listAgentRunToolCalls(runId),
        getAgentRunReport(runId)
      ])
      agentEvents.value = events
      agentToolCalls.value = toolCalls
      agentRunReport.value = report
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '任务已执行，但加载详情失败，请刷新任务记录', 'warning')
    }
  }

  function isAgentRunTerminal(status) {
    return ['completed', 'completed_with_budget_stop', 'approval_required', 'waiting_user_input', 'rejected', 'failed'].includes(status)
  }

  async function refreshAgentRunStreamState(runId) {
    const [run, events, toolCalls] = await Promise.all([
      getAgentRun(runId),
      fetchAgentRunEvents(runId),
      listAgentRunToolCalls(runId)
    ])
    agentRun.value = run
    if (events.length || agentEvents.value.length === 0) {
      agentEvents.value = events
    }
    agentToolCalls.value = toolCalls
    return run
  }

  function upsertAgentEvent(event) {
    if (!event?.id) return
    const index = agentEvents.value.findIndex(item => item.id === event.id)
    if (index >= 0) {
      agentEvents.value.splice(index, 1, event)
    } else {
      agentEvents.value = [...agentEvents.value, event].sort((a, b) => Number(a.sequence || 0) - Number(b.sequence || 0))
    }
  }

  function upsertOptimisticToolCall(event) {
    if (!event?.payload?.tool_name) return
    const p = event.payload
    const optimisticId = `optimistic-${event.sequence || event.id}`

    if (event.type === 'tool_started') {
      const exists = agentToolCalls.value.some(c => c.tool_name === p.tool_name && c.status === 'running')
      if (exists) return
      const entry = {
        id: optimisticId,
        tool_name: p.tool_name,
        tool_type: 'optimistic',
        status: 'running',
        input_payload: p.tool_payload || {},
        output_payload: {},
        error_message: '',
        approval_status: 'none',
        duration_ms: 0,
        decision_reason: p.decision_reason || '',
        reasoning_summary: p.reasoning_summary || '',
        streaming_text: '',
      }
      agentToolCalls.value = [...agentToolCalls.value, entry]
    } else if (event.type === 'tool_delta') {
      const idx = agentToolCalls.value.findIndex(c => c.tool_name === p.tool_name && c.status === 'running')
      if (idx >= 0) {
        const updated = {
          ...agentToolCalls.value[idx],
          streaming_text: `${agentToolCalls.value[idx].streaming_text || ''}${p.delta || ''}`,
        }
        agentToolCalls.value.splice(idx, 1, updated)
      }
    } else if (event.type === 'tool_finished') {
      const idx = agentToolCalls.value.findIndex(c => c.tool_name === p.tool_name && c.status === 'running')
      if (idx >= 0) {
        const updated = {
          ...agentToolCalls.value[idx],
          status: 'success',
          output_payload: p.result || {},
          reasoning_summary: p.reasoning_summary || agentToolCalls.value[idx].reasoning_summary || '',
          streaming_text: agentToolCalls.value[idx].streaming_text || '',
        }
        agentToolCalls.value.splice(idx, 1, updated)
      }
    } else if (event.type === 'tool_failed') {
      const idx = agentToolCalls.value.findIndex(c => c.tool_name === p.tool_name && c.status === 'running')
      if (idx >= 0) {
        const updated = {
          ...agentToolCalls.value[idx],
          status: 'failed',
          error_message: p.error || '',
          reasoning_summary: p.reasoning_summary || agentToolCalls.value[idx].reasoning_summary || '',
        }
        agentToolCalls.value.splice(idx, 1, updated)
      }
    }
  }

  function startAgentTypewriter(runId, source) {
    const text = String(source || '')
    if (!runId || !text) return
    if (agentTypewriterRunId.value === runId && agentTypewriterSource.value === text) return
    stopAgentTypewriter()
    agentTypewriterRunId.value = runId
    agentTypewriterSource.value = text
    agentTypewriterText.value = ''
    let index = 0
    const step = () => {
      const chunkSize = text.length > 1200 ? 16 : 6
      index = Math.min(index + chunkSize, text.length)
      agentTypewriterText.value = text.slice(0, index)
      if (index >= text.length) {
        stopAgentTypewriter(false)
      }
    }
    step()
    agentTypewriterTimer.value = window.setInterval(step, 18)
  }

  function stopAgentTypewriter(clear = true) {
    if (agentTypewriterTimer.value) {
      window.clearInterval(agentTypewriterTimer.value)
      agentTypewriterTimer.value = null
    }
    if (clear) {
      agentTypewriterRunId.value = ''
      agentTypewriterSource.value = ''
      agentTypewriterText.value = ''
    }
  }

  async function refreshAgentRunSnapshot(runId) {
    const streamingCalls = new Map(
      agentToolCalls.value
        .filter(call => call.status === 'running' && call.streaming_text)
        .map(call => [`${call.tool_name}:${JSON.stringify(call.input_payload || {})}`, call.streaming_text])
    )
    const [run, toolCalls] = await Promise.all([
      getAgentRun(runId),
      listAgentRunToolCalls(runId)
    ])
    agentRun.value = run
    agentToolCalls.value = toolCalls.map(call => {
      const key = `${call.tool_name}:${JSON.stringify(call.input_payload || {})}`
      return streamingCalls.has(key) ? { ...call, streaming_text: streamingCalls.get(key) } : call
    })
    return run
  }

  async function finalizeAgentRunStream(runId, options = {}, statusOverride = '') {
    if (agentRunFinalizedId.value === runId && isAgentRunTerminal(agentRun.value?.status)) return
    stopAgentRunEventStream()
    stopAgentRunPolling()

    let finalRun = null
    try {
      finalRun = await refreshAgentRunSnapshot(runId)
    } catch (error) {
      finalRun = agentRun.value
    }

    if (statusOverride && finalRun && !isAgentRunTerminal(finalRun.status)) {
      finalRun = { ...finalRun, status: statusOverride }
      agentRun.value = finalRun
    }

    if (!finalRun || !isAgentRunTerminal(finalRun.status)) {
      startAgentRunPolling(runId, options)
      return
    }

    agentRunFinalizedId.value = runId
    agentLoading.value = false
    await refreshAgentRunArtifacts(runId)
    if (agentRun.value?.final_output) {
      startAgentTypewriter(runId, agentRun.value.final_output)
    }
    await loadAgentTools()
    await loadAgentRuns()
    if (options.resetExplicitTool) {
      resetExplicitAgentTool()
    }
    showMessage(getAgentRunMessage(finalRun?.status), getAgentRunMessageType(finalRun?.status))
  }

  function startAgentRunEventStream(runId, options = {}) {
    stopAgentRunEventStream()
    const controller = new AbortController()
    agentRunEventAbortController.value = controller
    startAgentRunPolling(runId, options)
    streamAgentRunEvents(
      runId,
      {
        onEvent: async (event) => {
          upsertAgentEvent(event)
          if (event.type === 'tool_started' || event.type === 'tool_delta' || event.type === 'tool_finished' || event.type === 'tool_failed') {
            upsertOptimisticToolCall(event)
          }
          if (event.type === 'plan_created' && event.payload?.plan) {
            agentRun.value = { ...agentRun.value, plan: event.payload.plan }
          }
          if (event.type === 'response_created' && event.payload?.final_output) {
            agentRun.value = { ...agentRun.value, final_output: event.payload.final_output }
            startAgentTypewriter(runId, event.payload.final_output)
          }
          if (event.type === 'run_finished' || event.type === 'run_failed') {
            const status = event.payload?.status || 'completed'
            agentRun.value = { ...agentRun.value, status }
            await finalizeAgentRunStream(runId, options, status)
          }
        },
        onDone: async () => {
          if (agentRunEventAbortController.value !== controller) return
          const run = await refreshAgentRunSnapshot(runId)
          let statusOverride = ''
          if (!isAgentRunTerminal(run.status)) {
            // DB status may lag behind events; check events for terminal status
            const terminalEvent = [...agentEvents.value].reverse().find(
              e => e.type === 'run_finished' || e.type === 'run_failed'
            )
            if (terminalEvent?.payload?.status) {
              statusOverride = terminalEvent.payload.status
            } else {
              startAgentRunPolling(runId, options)
              return
            }
          }
          await finalizeAgentRunStream(runId, options, statusOverride)
        },
      },
      { signal: controller.signal }
    ).catch(error => {
      if (error.name === 'AbortError') return
      if (agentRunEventAbortController.value !== controller) return
      stopAgentRunEventStream()
      startAgentRunPolling(runId, options)
    })
  }

  function stopAgentRunEventStream() {
    if (!agentRunEventAbortController.value) return
    agentRunEventAbortController.value.abort()
    agentRunEventAbortController.value = null
  }

  function startAgentRunPolling(runId, options = {}) {
    stopAgentRunPolling()
    const baseInterval = 1200
    const maxInterval = 10000
    const maxPolls = 100
    let pollCount = 0
    let consecutiveErrors = 0
    let currentInterval = baseInterval
    let timerId = null

    const scheduleNext = () => {
      timerId = window.setTimeout(poll, currentInterval)
      agentRunPollingTimer.value = timerId
    }

    const poll = async () => {
      try {
        pollCount += 1
        const run = await refreshAgentRunStreamState(runId)
        consecutiveErrors = 0
        currentInterval = baseInterval
        if (pollCount >= maxPolls) {
          stopAgentRunPolling()
          agentLoading.value = false
          showMessage('任务轮询超时，请手动刷新任务记录', 'warning')
          return
        }
        if (!isAgentRunTerminal(run.status)) {
          if (pollCount >= 8) {
            const terminalEvent = [...agentEvents.value].reverse().find(
              e => e.type === 'run_finished' || e.type === 'run_failed'
            )
            if (terminalEvent?.payload?.status) {
              await finalizeAgentRunStream(runId, options, terminalEvent.payload.status)
              return
            }
          }
          scheduleNext()
          return
        }
        await finalizeAgentRunStream(runId, options)
      } catch (error) {
        consecutiveErrors += 1
        if (consecutiveErrors >= 5) {
          stopAgentRunPolling()
          agentLoading.value = false
          showMessage(error.response?.data?.detail || error.message || '任务流刷新失败，请手动刷新任务记录', 'warning')
          return
        }
        // 指数退避：1.2s → 2.4s → 4.8s → 9.6s
        currentInterval = Math.min(baseInterval * Math.pow(2, consecutiveErrors - 1), maxInterval)
        scheduleNext()
      }
    }
    poll()
  }

  function stopAgentRunPolling() {
    if (!agentRunPollingTimer.value) return
    window.clearInterval(agentRunPollingTimer.value)
    agentRunPollingTimer.value = null
  }

  function resetExplicitAgentTool() {
    agentSelectedToolName.value = ''
    agentToolPayloadText.value = '{}'
    showAgentAdvancedPayload.value = false
  }

  function handleNewAgentThread() {
    stopAgentRunPolling()
    stopAgentRunEventStream()
    stopAgentTypewriter()
    activeAgentSection.value = 'run'
    agentRun.value = null
    agentEvents.value = []
    agentToolCalls.value = []
    agentRunReport.value = null
    agentRunAIEvaluation.value = null
    toolArtifacts.value = {}
    _lastArtifactIndex = 0
    agentRunFinalizedId.value = ''
    agentInput.value = ''
    agentRejectReason.value = ''
    agentHumanReply.value = ''
    resetExplicitAgentTool()
  }

  async function handleSelectAgentRun(runId) {
    agentLoading.value = true
    activeAgentSection.value = 'run'
    showAgentRunDetails.value = false
    try {
      await loadAgentRunDetails(runId)
      agentRejectReason.value = ''
      agentHumanReply.value = ''
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载任务详情失败', 'error')
    } finally {
      agentLoading.value = false
    }
  }

  async function handleRunDraftFromTopic(topic) {
    const selectedTopic = String(topic || '').trim()
    if (!selectedTopic) return
    agentPlatformMode.value = getCurrentAgentPlatformValue()
    agentInput.value = `基于选题「${selectedTopic}」写一篇内容草稿`
    agentSelectedToolName.value = 'content.write_draft'
    await nextTick()
    agentToolPayloadText.value = JSON.stringify({ topic: selectedTopic }, null, 2)
    showAgentAdvancedPayload.value = false
    await handleAgentRun()
  }

  async function handleRunVisualFromDraft() {
    const articleContent = agentDraftContent.value
    if (!articleContent) return
    agentPlatformMode.value = getCurrentAgentPlatformValue()
    agentInput.value = `基于当前草稿生成适合${getCurrentAgentPlatformLabel()}的视觉要点`
    agentSelectedToolName.value = 'content.extract_visual_payload'
    await nextTick()
    agentToolPayloadText.value = JSON.stringify({ article_content: articleContent }, null, 2)
    showAgentAdvancedPayload.value = false
    await handleAgentRun()
  }

  async function handleRunImageFromVisualPoints() {
    if (!agentVisualPoints.value.length) return
    agentPlatformMode.value = getCurrentAgentPlatformValue()
    agentInput.value = `根据当前视觉要点生成一张适合${getCurrentAgentPlatformLabel()}的配图`
    agentSelectedToolName.value = 'content.generate_image'
    await nextTick()
    agentToolPayloadText.value = JSON.stringify({ prompt: agentReadableResult.value }, null, 2)
    showAgentAdvancedPayload.value = false
    await handleAgentRun()
  }

  async function handleRefreshAgentRunReport() {
    if (!agentRun.value?.id) return
    agentRunReportLoading.value = true
    agentRunAIEvaluation.value = null
    try {
      agentRunReport.value = await getAgentRunReport(agentRun.value.id)
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载任务复盘报告失败', 'error')
    } finally {
      agentRunReportLoading.value = false
    }
  }

  async function handleAgentAIEvaluate() {
    if (!agentRun.value?.id) return
    agentRunAIEvaluationLoading.value = true
    try {
      const result = await aiEvaluateAgentRun(agentRun.value.id)
      agentRunAIEvaluation.value = result
      if (result.created) {
        await loadEvolutionCandidates()
      }
      showMessage(result.reason || 'AI 分析已完成', result.created ? 'success' : 'info')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || 'AI 分析失败', 'error')
    } finally {
      agentRunAIEvaluationLoading.value = false
    }
  }

  async function handleAgentApproval(action) {
    if (!agentRun.value) return
    agentLoading.value = true
    stopAgentRunPolling()
    stopAgentRunEventStream()
    agentRunAIEvaluation.value = null
    try {
      const payload = action === 'approve'
        ? { action: 'approve' }
        : { action: 'reject', reason: agentRejectReason.value || '人工拒绝执行' }
      const updatedRun = await resumeAgentRun(agentRun.value.id, payload)
      agentRun.value = updatedRun
      await refreshAgentRunArtifacts(updatedRun.id)
      agentRejectReason.value = ''
      agentHumanReply.value = ''
      if (isAgentRunTerminal(updatedRun.status)) {
        showMessage(getAgentRunMessage(updatedRun.status), getAgentRunMessageType(updatedRun.status))
        await loadAgentRuns()
      } else {
        startAgentRunEventStream(updatedRun.id)
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '任务确认失败', 'error')
    } finally {
      agentLoading.value = false
    }
  }

  async function handleAgentHumanInput(action) {
    if (!agentRun.value) return
    agentLoading.value = true
    stopAgentRunPolling()
    stopAgentRunEventStream()
    agentRunAIEvaluation.value = null
    try {
      const message = action === 'answer' ? agentHumanReply.value.trim() : ''
      const updatedRun = await resumeAgentRun(agentRun.value.id, { action, message })
      agentRun.value = updatedRun
      await refreshAgentRunArtifacts(updatedRun.id)
      agentHumanReply.value = ''
      if (isAgentRunTerminal(updatedRun.status)) {
        showMessage(getAgentRunMessage(updatedRun.status), getAgentRunMessageType(updatedRun.status))
        await loadAgentRuns()
      } else {
        startAgentRunEventStream(updatedRun.id)
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '继续执行失败', 'error')
    } finally {
      agentLoading.value = false
    }
  }

  function getAgentRunMessage(status) {
    if (status === 'completed') return '任务已完成'
    if (status === 'completed_with_budget_stop') return '已按成本预算停止，当前结果已保留'
    if (status === 'approval_required') return '任务已暂停，等待人工确认'
    if (status === 'waiting_user_input') return '任务已暂停，等待补充信息'
    if (status === 'rejected') return '任务已忽略'
    if (status === 'failed') return '任务失败'
    return '任务状态已更新'
  }

  function getAgentRunMessageType(status) {
    if (status === 'completed') return 'success'
    if (status === 'completed_with_budget_stop') return 'warning'
    if (status === 'failed' || status === 'rejected') return 'error'
    if (status === 'approval_required' || status === 'waiting_user_input') return 'warning'
    return 'info'
  }

  function getBudgetProfileLabel(profile) {
    const labels = {
      deep: '深度',
      mimo_1m_deep: '1M 深度'
    }
    return labels[profile] || '标准'
  }

  function cycleAgentPermissionMode() {
    const currentIndex = agentPermissionModes.findIndex(item => item.value === agentPermissionMode.value)
    const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % agentPermissionModes.length
    agentPermissionMode.value = agentPermissionModes[nextIndex].value
  }

  function cycleAgentSelectedTool() {
    const enabledTools = agentTools.value.filter(tool => tool.is_enabled).map(tool => tool.name)
    const options = ['', ...enabledTools]
    const currentIndex = options.indexOf(agentSelectedToolName.value)
    const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % options.length
    agentSelectedToolName.value = options[nextIndex]
  }

  function cycleAgentPlatformMode() {
    const currentIndex = agentPlatformModes.findIndex(item => item.value === agentPlatformMode.value)
    const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % agentPlatformModes.length
    agentPlatformMode.value = agentPlatformModes[nextIndex].value
  }

  function getAgentPlatformLabel(platform) {
    const current = agentPlatformModes.find(item => item.value === platform)
    return current?.label || '自动识别'
  }

  function getCurrentAgentPlatformLabel() {
    const platform = getCurrentAgentPlatformValue()
    return getAgentPlatformLabel(platform)
  }

  function getCurrentAgentPlatformValue() {
    return agentRun.value?.metadata?.platform || agentPlatformMode.value || 'auto'
  }

  function getPermissionModeLabel(mode) {
    const current = agentPermissionModes.find(item => item.value === mode)
    return current?.label || '默认权限'
  }

  function getLineageNodeTitle(nodeId, evolutionLineage) {
    const node = evolutionLineage?.nodes?.find(item => item.id === nodeId)
    return node?.title || nodeId
  }

  async function handleLineageNodeClick(node) {
    if (['agent_run', 'experiment_run'].includes(node.node_type)) {
      await handleSelectAgentRun(node.ref_id)
      return
    }
    if (node.node_type === 'candidate') {
      showMessage('优化建议可在列表中继续查看效果或来源链', 'info')
    }
  }

  // ============== Return ==============
  return {
    // Refs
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
    agentRunPollingTimer,
    agentRunEventAbortController,
    agentRunFinalizedId,
    agentTypewriterTimer,
    agentTypewriterRunId,
    agentTypewriterSource,
    agentTypewriterText,
    agentPermissionMode,
    agentUsePublishedSkills,
    agentPlatformMode,
    agentSelectedToolName,
    agentToolPayloadText,
    showAgentAdvancedPayload,
    showAgentRunDetails,
    showAgentRunSettings,
    activeAgentSection,

    // Constants
    agentPermissionModes,
    agentPlatformModes,

    // Computed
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

    // Functions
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
    mergeCurrentAgentRunFromList,
  }
}
