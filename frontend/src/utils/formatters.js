// =============================================================================
// Agent 工具/结果格式化
// =============================================================================

export function formatReadableAgentResult(run, toolCall) {
  const payload = toolCall?.output_payload || {}
  const toolName = toolCall?.tool_name || ''
  const finalOutput = String(run?.final_output || '').trim()

  if (finalOutput && !isGenericAgentFinalOutput(finalOutput)) {
    return finalOutput
  }

  if (toolName === 'content.plan_topics' && Array.isArray(payload.topics) && payload.topics.length > 0) {
    const persisted = formatPersistedContentSummary(payload)
    return `已生成选题：\n${payload.topics.map((topic, index) => `${index + 1}. ${topic}`).join('\n')}${persisted}`
  }

  if (toolName === 'content.write_draft' && payload.article_content) {
    return `${String(payload.article_content)}${formatPersistedContentSummary(payload)}`
  }

  if (toolName === 'content.extract_visual_payload' && Array.isArray(payload.visual_points) && payload.visual_points.length > 0) {
    return `已生成视觉要点：\n${payload.visual_points.map((point, index) => `${index + 1}. ${formatResultLine(point)}`).join('\n')}`
  }

  if (toolName === 'content.generate_image') {
    if (payload.url) return `配图已生成：${payload.url}`
    if (payload.success === false) return '配图生成未返回可用图片，请查看能力调用记录里的错误或返回值。'
  }

  if (toolName === 'content.search_history') {
    return formatHistorySearchSummary(payload)
  }

  if (toolName === 'content.asset_lookup') {
    return formatAssetLookupSummary(payload)
  }

  if (toolName === 'content.fetch_trends') {
    return formatTrendReferenceSummary(payload)
  }

  if (payload.message) {
    return String(payload.message)
  }

  if (payload && Object.keys(payload).length > 0) {
    return formatAgentPayload(payload)
  }

  return ''
}

export function formatResultLine(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch (error) {
    return String(value)
  }
}

export function isGenericAgentFinalOutput(value) {
  return [
    '任务已完成，工具结果已写入 Agent Run 事件流。',
    '任务已完成，审批后的工具结果已写入 Agent Run 事件流。',
    '任务已完成，详细结果见能力调用记录。',
    '任务已完成，但没有返回可展示结果。'
  ].includes(value)
}

export function getToolDecisionReason(call) {
  const reason = call?.decision_reason || call?.output_payload?._audit?.decision_reason || call?.output_payload?.decision_reason || ''
  return String(reason || '').trim()
}

export function getToolPurposeText(call) {
  const labels = {
    'content.plan_topics': '把业务方向拆成可选题目',
    'content.write_draft': '把选题写成可发布草稿',
    'content.extract_visual_payload': '把正文转成视觉 brief',
    'content.generate_image': '根据视觉 brief 生成配图',
    'content.search_history': '查找历史内容参考',
    'content.asset_lookup': '查找可用素材',
    'content.fetch_trends': '查询今日热点和爆款参考'
  }
  return labels[call?.tool_name] || '执行当前任务所需能力'
}

export function getToolDecisionText(call) {
  const reason = getToolDecisionReason(call)
  const labels = {
    '用户在工作台中指定了执行能力': '你在输入框里指定了这个能力。',
    '人工审批通过后继续执行': '你确认后继续执行这个能力。',
    '模型通过原生 tool calling 选择该工具': '模型根据当前任务和可用能力选择了它。'
  }
  return labels[reason] || reason || '系统根据当前任务自动选择。'
}

export function getToolReasoningSummary(call) {
  const payload = call?.output_payload || {}
  const summary = payload._audit?.reasoning_summary || payload.reasoning_summary || ''
  return String(summary || '').trim()
}

export function getToolThreadText(call) {
  const summary = getToolReasoningSummary(call)
  if (summary) return summary
  return getToolDecisionText(call)
}

export function getToolThreadItems(call) {
  const items = [
    `用途：${getToolPurposeText(call)}`,
    `输入：${getToolInputSummary(call)}`,
    `结果：${getToolOutputSummary(call)}`
  ]
  if (call?.error_message) {
    items.push(`错误：${call.error_message}`)
  }
  return items
}

export function getToolInputSummary(call) {
  const payload = call?.input_payload || {}
  const toolName = call?.tool_name || ''
  if (toolName === 'content.plan_topics') {
    return summarizeText(payload.topic_direction, '未提供主题方向')
  }
  if (toolName === 'content.write_draft') {
    return summarizeText(payload.topic, '未提供选题')
  }
  if (toolName === 'content.extract_visual_payload') {
    const topic = payload.selected_topic ? `选题：${payload.selected_topic}；` : ''
    return `${topic}${summarizeText(payload.article_content, '未提供正文')}`
  }
  if (toolName === 'content.generate_image') {
    return summarizeText(payload.prompt, '未提供视觉 brief')
  }
  if (toolName === 'content.search_history' || toolName === 'content.asset_lookup') {
    return summarizeText(payload.query, '未提供查询词')
  }
  if (toolName === 'content.fetch_trends') {
    return `${payload.platform || 'auto'}：${summarizeText(payload.query, '未提供查询词')}`
  }
  return summarizeObject(payload)
}

export function getToolOutputSummary(call) {
  const payload = call?.output_payload || {}
  const toolName = call?.tool_name || ''
  if (call?.streaming_text) {
    return call.streaming_text
  }
  if (call?.status === 'running') {
    return '正在执行...'
  }
  if (call?.status === 'approval_required') {
    return payload?.policy?.reason || '这个能力需要确认后才会执行。'
  }
  if (call?.status === 'failed') {
    return call?.error_message || '调用失败，系统会尝试修正参数或请求补充信息。'
  }
  if (toolName === 'content.plan_topics' && Array.isArray(payload.topics)) {
    const topics = payload.topics.length ? payload.topics.slice(0, 4).map((topic, index) => `${index + 1}. ${topic}`).join('\n') : '未返回选题'
    return `${topics}${formatPersistedContentSummary(payload)}`
  }
  if (toolName === 'content.write_draft') {
    return `${summarizeText(payload.article_content, '未返回草稿', 260)}${formatPersistedContentSummary(payload)}`
  }
  if (toolName === 'content.extract_visual_payload' && Array.isArray(payload.visual_points)) {
    return payload.visual_points.length ? payload.visual_points.slice(0, 5).map((point, index) => `${index + 1}. ${formatResultLine(point)}`).join('\n') : '未返回视觉要点'
  }
  if (toolName === 'content.generate_image') {
    return payload.url ? `图片已生成：${payload.url}` : '未返回可用图片'
  }
  if (toolName === 'content.search_history') {
    return formatHistorySearchSummary(payload)
  }
  if (toolName === 'content.asset_lookup') {
    return formatAssetLookupSummary(payload)
  }
  if (toolName === 'content.fetch_trends') {
    return formatTrendReferenceSummary(payload)
  }
  return payload.message || summarizeObject(payload)
}

export function formatHistorySearchSummary(payload) {
  const results = Array.isArray(payload?.results) ? payload.results : []
  const runs = Array.isArray(payload?.runs) ? payload.runs : []
  const lines = []
  if (results.length) {
    lines.push(...results.slice(0, 4).map(item => {
      const metrics = item.latest_metrics || {}
      const rate = metrics.engagement_rate != null ? `，互动率 ${formatRate(metrics.engagement_rate)}` : ''
      const signal = formatPerformanceSignal(item.performance_signal)
      return `内容《${item.title || item.topic || '未命名'}》${item.platform ? `（${item.platform}）` : ''}${signal}${rate}`
    }))
  }
  if (runs.length) {
    lines.push(...runs.slice(0, 3).map(item => `任务《${item.title || '未命名任务'}》：${summarizeText(item.final_output || item.input_text, '暂无摘要', 90)}`))
  }
  return lines.length ? lines.join('\n') : (payload?.message || '没有找到匹配的历史记录')
}

export function formatAssetLookupSummary(payload) {
  const assets = Array.isArray(payload?.assets) ? payload.assets : []
  const refs = Array.isArray(payload?.content_references) ? payload.content_references : []
  const lines = []
  if (assets.length) {
    lines.push(...assets.slice(0, 4).map(item => `${item.asset_type || '素材'}：${item.uri || item.source || item.id}`))
  }
  if (refs.length) {
    lines.push(...refs.slice(0, 3).map(item => {
      const signal = formatPerformanceSignal(item.performance_signal)
      return `可参考内容《${item.title || item.topic || '未命名'}》${signal}${item.published_url ? `：${item.published_url}` : ''}`
    }))
  }
  return lines.length ? lines.join('\n') : (payload?.message || '没有找到匹配素材')
}

export function formatTrendReferenceSummary(payload) {
  const items = Array.isArray(payload?.items) ? payload.items : []
  const warnings = Array.isArray(payload?.source_warnings) ? payload.source_warnings : []
  const lines = []
  if (payload?.summary) {
    lines.push(String(payload.summary))
  } else if (items.length) {
    lines.push(`已获取 ${items.length} 条趋势参考。`)
  }
  if (items.length) {
    lines.push(...items.slice(0, 5).map((item, index) => {
      const source = item.source ? `｜${item.source}` : ''
      return `${index + 1}. ${item.title || '未命名趋势'}${source}`
    }))
  }
  if (warnings.length) {
    lines.push(`数据来源提醒：${warnings.length} 个来源暂不可用。`)
  }
  return lines.length ? lines.join('\n') : '趋势源没有返回可用内容。'
}

export function formatPersistedContentSummary(payload) {
  const persisted = Array.isArray(payload?.persisted_content_pieces) ? payload.persisted_content_pieces : []
  if (!persisted.length) return ''
  return `\n\n已沉淀内容记录：${persisted.length} 条`
}

export function formatPerformanceSignal(signal) {
  if (!signal || typeof signal !== 'object') return ''
  const label = signal.label || ''
  const recommendation = signal.recommendation || ''
  if (!label && !recommendation) return ''
  return `，${label || '有反馈'}${recommendation ? `，建议：${recommendation}` : ''}`
}

export function getContentPerformanceHint(metrics) {
  if (!metrics) return '暂无指标反馈'
  const engagementRate = Number(metrics.engagement_rate || 0)
  const conversions = Number(metrics.conversions || 0)
  if (engagementRate >= 0.08 || conversions > 0) {
    return '表现较好：后续可以参考这条内容的标题钩子、场景表达和转化动作。'
  }
  if (engagementRate >= 0.03) {
    return '表现中等：可以继续观察，并加强首屏承诺、具体场景和行动引导。'
  }
  return '表现偏弱：建议复盘主题是否具体、业务场景是否清晰，避免直接复用。'
}

export function summarizeText(value, fallback = '暂无', maxLength = 180) {
  const text = String(value || '').replace(/\s+/g, ' ').trim()
  if (!text) return fallback
  return text.length > maxLength ? `${text.slice(0, maxLength)}...` : text
}

export function summarizeObject(value) {
  try {
    const text = JSON.stringify(value || {}, null, 0)
    return summarizeText(text, '暂无可读摘要', 180)
  } catch (error) {
    return '暂无可读摘要'
  }
}

export function normalizeAgentImageUrl(url) {
  const value = String(url || '').trim()
  if (!value) return ''
  return value
}

export function extractImageUrlFromText(text) {
  const value = String(text || '')
  const match = value.match(/(https?:\/\/\S+|\/static\/images\/generated\/\S+\.(?:png|jpg|jpeg|webp))/i)
  return match ? normalizeAgentImageUrl(match[1]) : ''
}

export function formatAgentPayload(payload) {
  return JSON.stringify(payload || {}, null, 2)
}

// =============================================================================
// Tool / MCP 显示名称
// =============================================================================

export function getToolDisplayName(tool) {
  const toolName = typeof tool === 'string' ? tool : tool?.name
  const displayName = typeof tool === 'string' ? '' : tool?.display_name
  const labels = {
    'content.plan_topics': '选题策划',
    'content.write_draft': '内容草稿',
    'content.extract_visual_payload': '视觉要点',
    'content.generate_image': '生成配图',
    'content.search_history': '历史内容',
    'content.asset_lookup': '素材查询',
    'content.fetch_trends': '今日热点 / 爆款参考'
  }
  return labels[toolName] || displayName || toolName || '未命名能力'
}

export function getToolDescription(tool) {
  const name = typeof tool === 'string' ? tool : tool?.name
  const description = typeof tool === 'string' ? '' : tool?.description
  const descriptions = {
    'content.plan_topics': '根据业务方向、历史反馈和经验生成候选选题。',
    'content.write_draft': '围绕选题生成对应平台的内容草稿。',
    'content.extract_visual_payload': '把正文转成配图可用的视觉要点和场景 brief。',
    'content.generate_image': '调用生图模型生成配图，通常需要确认后执行。',
    'content.search_history': '检索历史内容和指标表现，给新任务提供参考。',
    'content.asset_lookup': '检索已有素材、图片和内容引用。',
    'content.fetch_trends': '从已配置的数据来源查询今日热点、爆款参考和趋势素材。'
  }
  return descriptions[name] || summarizeText(description, '外部连接能力，启用后可由 Agent 在任务中调用。', 120)
}

export function getToolSourceLabel(tool) {
  const type = typeof tool === 'string' ? '' : tool?.tool_type
  if (type === 'mcp_tool') return '外部连接'
  if (type === 'http_tool') return 'HTTP 能力'
  if (type === 'internal_tool') return '内置能力'
  return '内置能力'
}

export function getMcpTransportLabel(transport) {
  const labels = {
    stdio: '本地命令',
    streamable_http: 'HTTP',
    sse: 'SSE'
  }
  return labels[transport] || transport || '连接'
}

export function getMcpConnectionTarget(server) {
  if (!server) return '未配置'
  if (server.transport === 'stdio') return summarizeText(server.command, '未填写命令', 32)
  return summarizeText(server.url, '未填写地址', 32)
}

export function getMcpToolDescription(tool) {
  return summarizeText(tool?.description, '该外部能力未提供说明，启用前建议确认用途和风险。', 110)
}

// =============================================================================
// 状态 / 速率 / 分数格式化
// =============================================================================

export function getRunStatusLabel(status) {
  const labels = {
    active: '可用',
    approved: '已确认',
    approval_required: '待确认',
    candidate: '待确认',
    completed: '已完成',
    completed_with_budget_stop: '预算停止',
    deprecated: '旧版本',
    draft: '草稿',
    error: '异常',
    experiment_draft: '测试草稿',
    failed: '失败',
    failure: '失败',
    pending: '等待中',
    published: '已发布',
    queued: '启动中',
    ready_to_publish: '待发布',
    rejected: '已忽略',
    running: '执行中',
    success: '成功',
    waiting_user_input: '待补充',
    waiting_review: '待确认'
  }
  return labels[status] || status || '未知'
}

export function getConnectionStatusLabel(status) {
  const labels = {
    active: '可用',
    disabled: '停用',
    error: '异常',
    pending: '待连接'
  }
  return labels[status] || status || '未知'
}

export function getRiskLabel(level) {
  const labels = {
    low: '低风险',
    medium: '中风险',
    high: '高风险',
    critical: '高风险'
  }
  return labels[level] || level || '未知风险'
}

export function getCandidateStatusLabel(status) {
  const labels = {
    approved: '待发布',
    candidate: '待确认',
    published: '已发布',
    published_tracking: '追踪中',
    ready_to_publish: '待发布',
    rejected: '已忽略',
    waiting_review: '待确认'
  }
  return labels[status] || getRunStatusLabel(status)
}

export function formatRate(value) {
  return `${(Number(value || 0) * 100).toFixed(2)}%`
}

export function formatScore(value) {
  return Number(value || 0).toFixed(4)
}

export function formatInteger(value) {
  return Number(value || 0).toLocaleString()
}

export function formatDuration(ms) {
  if (!ms) return '0ms'
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

export function formatReportDuration(value) {
  if (value === null || value === undefined) return '未完成'
  return formatDuration(Number(value || 0))
}

// =============================================================================
// Skill 规则标签
// =============================================================================

export function getSkillStatusLabel(status) {
  const labels = {
    active: '可用',
    approved: '已确认',
    deprecated: '旧版本',
    draft: '草稿',
    published: '已发布'
  }
  return labels[status] || getRunStatusLabel(status)
}

export function getPriorityLabel(priority) {
  const labels = {
    high: '高',
    medium: '中',
    low: '低',
    none: '暂无'
  }
  return labels[priority] || priority || '暂无'
}

export function formatSkillVersionLabel(version) {
  if (!version) return ''
  const key = version.skill_key || version.skill_id || '运营规则'
  const number = version.version ? ` v${version.version}` : ''
  return `${key}${number}`
}

export function getSkillDisplayTitle(skill) {
  if (!skill) return '运营规则'
  return skill.name || getSkillKeyLabel(skill.key)
}

export function getSkillKeyLabel(key) {
  const labels = {
    content_ops: '内容运营规则'
  }
  return labels[key] || key || '运营规则'
}

export function getSkillDescription(skill) {
  return summarizeText(skill?.description, '用于约束 Agent 在任务中的选题、写作、视觉和工具使用方式。', 120)
}

export function getSkillRuleSummary(version) {
  return summarizeText(version?.prompt_rules, '暂无规则说明', 140)
}

export function getSkillAllowedToolsText(version) {
  const tools = version?.tool_policy?.allowed_tools
  if (!Array.isArray(tools) || tools.length === 0) return '未限制具体能力'
  return tools.map(tool => getToolDisplayName(tool)).join('、')
}

export function getSkillVersionStatusHint(version) {
  if (version?.status === 'published') return '运行任务时可选择启用'
  if (version?.status === 'draft') return '草稿版本，发布后才会生效'
  if (version?.status === 'deprecated') return '旧版本，不建议继续使用'
  return '等待确认'
}

export function getSkillEvaluationHint(evaluation) {
  if (!evaluation) return '暂无效果数据'
  const level = evaluation.confidence_level
  if (level === 'low') return '样本不足：先继续运行任务并录入真实指标，再生成优化建议。'
  if (evaluation.metric_snapshot_count <= 0) return '缺少指标：需要为关联内容录入曝光、互动和转化数据。'
  if (level === 'high') return '证据较充分：可基于效果生成下一轮优化建议。'
  return '已有初步信号：建议继续扩大样本后再判断是否固化。'
}

export function getConfidenceLabel(level) {
  const labels = {
    high: '高',
    medium: '中',
    low: '低'
  }
  return labels[level] || level || '未知'
}

// =============================================================================
// Memory 经验标签
// =============================================================================

export function getMemoryTypeLabel(type) {
  const labels = {
    user_preference: '用户偏好',
    business_fact: '业务事实',
    workflow_lesson: '运营经验',
    skill_instruction: '规则补充'
  }
  return labels[type] || type || '经验'
}

export function getMemorySourceLabel(sourceRef) {
  const value = String(sourceRef || '')
  if (value.startsWith('metric_snapshot:')) return '来自内容指标反馈'
  if (value.startsWith('campaign_rollup:')) return '来自活动复盘汇总'
  if (value.startsWith('agent_run:')) return '来自任务复盘'
  return value ? '来自人工录入' : '来源未标注'
}

export function getMemoryConfidenceLevel(confidence) {
  const score = Number(confidence || 0)
  if (score >= 85) return 'high'
  if (score >= 70) return 'medium'
  return 'low'
}

export function getMemoryConfidenceText(confidence) {
  const labels = {
    high: '高可信',
    medium: '中可信',
    low: '低可信'
  }
  return `${labels[getMemoryConfidenceLevel(confidence)]} ${Number(confidence || 0)}`
}

export function getMemorySummary(memory) {
  const text = String(memory?.content || '').trim()
  if (!text) return '暂无经验内容'
  const firstSentence = text.match(/^(.+?[。！？.!?])/)
  return summarizeText(firstSentence?.[1] || text, '暂无经验内容', 120)
}

export function getMemoryReviewHint(memory) {
  const content = String(memory?.content || '')
  const confidence = Number(memory?.confidence || 0)
  if (content.includes('表现较好') || content.includes('表现最好')) {
    return '适合采纳：可作为后续选题、标题或视觉表达的正向参考。'
  }
  if (content.includes('表现偏弱') || content.includes('表现较弱')) {
    return '谨慎采纳：更适合作为避坑经验，避免重复低效表达。'
  }
  if (content.includes('表现中等')) {
    return '可参考：建议配合更多样本后再扩大使用。'
  }
  if (confidence < 70) {
    return '样本偏少：建议先保留观察，确认业务合理性后再采纳。'
  }
  return '建议人工判断：确认与当前业务场景一致后再采纳。'
}

export function getMemoryScopeType(scope) {
  const value = String(scope || 'user')
  if (value === 'user') return 'user'
  if (value.startsWith('campaign:')) return 'campaign'
  if (value.startsWith('content_piece:')) return 'content_piece'
  return 'other'
}

export function getMemoryScopeLabel(scope) {
  const value = String(scope || 'user')
  if (value === 'user') return '用户全局'
  if (value.startsWith('campaign:')) return `活动 ${shortId(value.slice('campaign:'.length))}`
  if (value.startsWith('content_piece:')) return `内容 ${shortId(value.slice('content_piece:'.length))}`
  return value
}

export function getMemoryScopeOrder(scope) {
  const type = getMemoryScopeType(scope)
  const orderMap = { user: 1, campaign: 2, content_piece: 3, other: 4 }
  return orderMap[type] || 9
}

// =============================================================================
// Evolution 优化建议标签
// =============================================================================

export function getEvolutionTypeLabel(type) {
  const labels = {
    prompt_improvement: '话术改进',
    visual_template_improvement: '视觉模板',
    workflow_strategy: '流程策略',
    skill_improvement: '运营规则改进'
  }
  return labels[type] || type
}

export function getEvolutionSourceLabel(candidate) {
  const proposedChange = candidate?.proposed_change || {}
  const evalResult = candidate?.eval_result || {}
  if (candidate?.source_run_id || proposedChange.source_run_id || evalResult.source_run_id) return '来自任务复盘'
  if (proposedChange.source_candidate_id) return '来自测试复盘'
  if (Array.isArray(proposedChange.source_memory_ids) && proposedChange.source_memory_ids.length > 0) return '来自已生效经验'
  return '来源待确认'
}

export function getEvolutionTargetLabel(target) {
  const value = String(target || '')
  if (value.includes('visual_template')) return '视觉要点与模板'
  if (value.includes('prompt')) return '内容生成话术'
  if (value.includes('planner')) return '任务规划策略'
  if (value.includes('skill')) return '运营规则版本'
  return value || '运营策略'
}

export function getEvolutionEvidenceText(candidate) {
  const proposedChange = candidate?.proposed_change || {}
  const evalResult = candidate?.eval_result || {}
  const evidenceCount = Number(evalResult.evidence_count || 0)
  if (evidenceCount > 0) return `${evidenceCount} 条已审核经验`
  const sourceMemories = Array.isArray(evalResult.source_memories) ? evalResult.source_memories.length : 0
  if (sourceMemories > 0) return `${sourceMemories} 条来源经验`
  if (candidate?.source_run_id || proposedChange.source_run_id || evalResult.source_run_id) return '1 次任务复盘'
  if (proposedChange.source_candidate_id) return '1 次实验复盘'
  return '暂无明确证据'
}

export function getEvolutionSummary(candidate) {
  const description = String(candidate?.description || '').trim()
  if (description) return summarizeText(description, '暂无说明', 160)
  const action = String(candidate?.proposed_change?.action || '').trim()
  return summarizeText(action, '暂无说明', 160)
}

export function getEvolutionDecisionHint(candidate) {
  const status = String(candidate?.status || '')
  const evidenceCount = Number(candidate?.eval_result?.evidence_count || 0)
  const priority = String(candidate?.eval_result?.evolution_priority || '')
  const confidence = Number(candidate?.proposed_change?.confidence || 0)
  if (status === 'published') return '已发布：继续收集真实内容指标，再查看效果或做测试复盘。'
  if (status === 'approved') return '已采纳：确认风险后可发布为运营规则，发布后再用实验任务采样。'
  if (status === 'rejected') return '已忽略：不会进入运营规则，也不会影响后续任务。'
  if (priority === 'high' || confidence >= 75 || evidenceCount >= 5) return '优先评估：证据较充分，适合先采纳后发布为小范围规则。'
  if (evidenceCount >= 2 || confidence >= 50) return '可小范围验证：建议先采纳，再通过测试任务观察效果。'
  return '谨慎处理：证据较少，建议先查看来源链或继续积累样本。'
}

export function getImpactDirectionLabel(direction) {
  const labels = {
    improved: '提升',
    regressed: '下降',
    neutral: '持平',
    not_enough_data: '样本不足',
    not_published: '未发布'
  }
  return labels[direction] || direction || '-'
}

export function getExperimentDecisionLabel(decision) {
  const labels = {
    continue_sampling: '继续采样',
    adopt_candidate: '建议推进',
    revise_candidate: '建议修正',
    rollback_candidate: '建议回滚',
    no_decision: '暂不判断'
  }
  return labels[decision] || decision || '-'
}

export function getEvidenceLevelLabel(level) {
  const labels = {
    insufficient: '不足',
    low: '低',
    medium: '中',
    high: '高'
  }
  return labels[level] || level || '-'
}

export function getLineageNodeTypeLabel(type) {
  const labels = {
    agent_run: '任务',
    ai_evaluation: 'AI 分析',
    candidate: '优化建议',
    memory: '经验',
    skill: '运营规则',
    skill_version: '版本',
    experiment_run: '测试任务',
    content_piece: '内容',
    metric_snapshot: '指标',
    experiment_review: 'AI 复盘'
  }
  return labels[type] || type || '节点'
}

export function hasReviewFollowupProposal(review) {
  const proposal = review?.followup_proposal || {}
  return Boolean(String(proposal.action || '').trim())
}

// =============================================================================
// 通用格式化 (ID / 时间)
// =============================================================================

export function shortId(value) {
  const text = String(value || '')
  if (text.length <= 8) return text
  return text.slice(0, 8)
}

export function formatEventTime(value) {
  if (!value) return ''
  return new Date(value).toLocaleTimeString()
}

export function formatDateTime(value) {
  if (!value) return '-'
  return new Date(value).toLocaleString()
}

// 获取节点显示名称
export function getNodeDisplayName(nodeName) {
  const nameMap = {
    'plan_topics': '选题规划',
    'write_draft': '文章写作',
    'extract_visuals': '提取配图要点',
    'generate_images': '生成配图'
  }
  return nameMap[nodeName] || nodeName
}
