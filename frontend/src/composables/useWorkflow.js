import { ref, computed } from 'vue'
import {
  streamStartWorkflow,
  streamSelectTopic,
  streamApproveArticle,
  streamRejectArticle,
  getWorkflowState,
  getAllThreads,
  deleteThread
} from '../api.js'
import { formatDuration, getNodeDisplayName } from '../utils/formatters.js'

export function useWorkflow({ showMessage, addStreamLog }) {
  // 侧边栏状态
  const sidebarOpen = ref(true)
  const loadingThreads = ref(false)
  const threadList = ref([])

  // 状态
  const currentStep = ref(0)
  const loading = ref(false)

  // 工作流数据
  const threadId = ref('')
  const workflowStatus = ref('')
  const interruptInfo = ref(null)

  // 步骤数据
  const topicDirection = ref('')
  const generatedTopics = ref([])
  const selectedTopic = ref('')
  const streamingTopicsText = ref('')
  const articleContent = ref('')
  const feedback = ref('')
  const imageUrls = ref([])
  const visualPoints = ref([])
  const nodeMetrics = ref([])

  // 计算属性 - 总耗时
  const totalDuration = computed(() => {
    const total = nodeMetrics.value.reduce((sum, m) => sum + (m.duration_ms || 0), 0)
    return formatDuration(total)
  })

  // 计算属性 - 总Token
  const totalTokens = computed(() => {
    return nodeMetrics.value.reduce((sum, m) => sum + (m.total_tokens || 0), 0)
  })

  // 启动工作流 (使用 LangGraph 官方 graph.astream)
  // 选题阶段使用非流式结构化输出，但通过 SSE 获取进度更新
  async function handleStart() {
    if (!topicDirection.value.trim()) return

    loading.value = true
    generatedTopics.value = []
    streamingTopicsText.value = ''

    // 立即切换到步骤1，这样用户才能看到加载状态
    currentStep.value = 1

    try {
      // 使用官方 graph.astream 流式启动工作流
      // 选题阶段后端使用非流式结构化输出，SSE 主要用于进度反馈
      await streamStartWorkflow(topicDirection.value, {
        // 初始化：获取 thread_id
        onInit: (data) => {
          threadId.value = data.thread_id
          addStreamLog('init', data, 'start')
        },
        // 开始事件
        onStart: (data) => {
          addStreamLog('start', data, 'start')
        },
        // 节点开始事件 (events 模式)
        onNodeStart: (data) => {
          addStreamLog('node_start', data, 'start')
        },
        // 节点结束事件 (events 模式)
        onNodeEnd: (data) => {
          addStreamLog('node_end', data, 'start')
          // 节点结束时可能包含 metrics 信息
          if (data.metrics) {
            nodeMetrics.value = [...nodeMetrics.value, data.metrics]
          }
        },
        // LLM 开始事件 (events 模式)
        onLlmStart: (data) => {
          addStreamLog('llm_start', data, 'start')
        },
        // LLM token 流式输出（events 模式）- 选题阶段是结构化输出，不会有 token
        onLlmToken: (content) => {
          // 选题阶段使用结构化输出，一般不会触发此回调
          // 但保留以兼容旧行为
          addStreamLog('llm_token', content, 'start')
        },
        // LLM 结束事件 (events 模式)
        onLlmEnd: (data) => {
          addStreamLog('llm_end', data, 'start')
        },
        // 节点更新事件（updates 模式会触发）
        onUpdate: (node, output) => {
          console.log('节点更新:', node, output)
          addStreamLog('update', { node, output }, 'start')
          // 子图名称是 topic_selection，内部包含 plan_topics 节点
          // updates 模式下返回的是子图名称
          if (node === 'topic_selection' || node === 'plan_topics' || node.includes('plan_topics')) {
            if (output.generated_topics?.length > 0) {
              generatedTopics.value = output.generated_topics
            }
          }
          if (output.node_metrics) {
            nodeMetrics.value = output.node_metrics
          }
        },
        // 状态事件 (values 模式)
        onState: (data) => {
          addStreamLog('state', data, 'start')
        },
        // 完成事件
        onDone: (data) => {
          addStreamLog('done', data, 'start')
          workflowStatus.value = data.status
          interruptInfo.value = data.interrupt_info

          // 从 interrupt_info 中获取选题列表
          if (data.interrupt_info?.options?.length > 0 && generatedTopics.value.length === 0) {
            generatedTopics.value = data.interrupt_info.options
          }

          // 使用最终状态的选题列表
          if (data.values?.generated_topics?.length > 0) {
            generatedTopics.value = data.values.generated_topics
          }
          if (data.values?.node_metrics) {
            nodeMetrics.value = data.values.node_metrics
          }
          streamingTopicsText.value = ''
          loading.value = false
          showMessage('选题已生成，请选择一个继续', 'success')
          fetchThreadList()
        },
        // 错误事件
        onError: (errorMsg) => {
          console.error('流式启动失败:', errorMsg)
          addStreamLog('error', { message: errorMsg }, 'start')
          loading.value = false
          streamingTopicsText.value = ''
          currentStep.value = 0
          showMessage(`启动失败: ${errorMsg}`, 'error')
        }
      }, 'updates')  // 选题阶段使用 updates 模式（非流式结构化输出）

    } catch (error) {
      loading.value = false
      streamingTopicsText.value = ''
      currentStep.value = 0
      showMessage(`启动失败: ${error.message}`, 'error')
    }
  }

  // 选择选题 (使用 LangGraph 官方 graph.astream)
  async function handleSelectTopic() {
    if (!selectedTopic.value) return

    loading.value = true
    currentStep.value = 2
    articleContent.value = ''

    try {
      // 使用官方 graph.astream 流式恢复工作流
      await streamSelectTopic(threadId.value, selectedTopic.value, {
        // 恢复事件
        onResume: (data) => {
          addStreamLog('resume', data, 'select_topic')
        },
        // 开始事件
        onStart: (data) => {
          addStreamLog('start', data, 'select_topic')
        },
        // 节点开始事件
        onNodeStart: (data) => {
          addStreamLog('node_start', data, 'select_topic')
        },
        // 节点结束事件
        onNodeEnd: (data) => {
          addStreamLog('node_end', data, 'select_topic')
        },
        // LLM 开始事件
        onLlmStart: (data) => {
          addStreamLog('llm_start', data, 'select_topic')
        },
        // LLM token 流式输出
        onLlmToken: (content) => {
          articleContent.value += content
          addStreamLog('llm_token', content, 'select_topic')
        },
        // LLM 结束事件
        onLlmEnd: (data) => {
          addStreamLog('llm_end', data, 'select_topic')
        },
        // 节点更新事件
        onUpdate: (node, output) => {
          console.log('节点更新:', node, output)
          addStreamLog('update', { node, output }, 'select_topic')
          if (node === 'write_draft' && output.article_content) {
            articleContent.value = output.article_content
          }
          if (output.node_metrics) {
            nodeMetrics.value = output.node_metrics
          }
        },
        // 完成事件
        onDone: (data) => {
          addStreamLog('done', data, 'select_topic')
          workflowStatus.value = data.status
          interruptInfo.value = data.interrupt_info
          // 使用最终状态的文章内容
          if (data.values?.article_content) {
            articleContent.value = data.values.article_content
          }
          if (data.values?.node_metrics) {
            nodeMetrics.value = data.values.node_metrics
          }
          loading.value = false
          showMessage('文章草稿已生成，请审核', 'success')
        },
        // 错误事件
        onError: (errorMsg) => {
          console.error('选题失败:', errorMsg)
          addStreamLog('error', { message: errorMsg }, 'select_topic')
          loading.value = false
          currentStep.value = 1
          showMessage(`操作失败: ${errorMsg}`, 'error')
        }
      }, 'events')

    } catch (error) {
      loading.value = false
      showMessage(`操作失败: ${error.message}`, 'error')
      currentStep.value = 1
    }
  }

  // 审核通过 (使用 LangGraph 官方 graph.astream)
  async function handleApprove() {
    loading.value = true
    currentStep.value = 3

    try {
      await streamApproveArticle(threadId.value, {
        // 恢复事件
        onResume: (data) => {
          addStreamLog('resume', data, 'approve')
        },
        // 开始事件
        onStart: (data) => {
          addStreamLog('start', data, 'approve')
        },
        // 节点更新
        onUpdate: (node, output) => {
          console.log('节点更新:', node, output)
          addStreamLog('update', { node, output }, 'approve')
          if (output.visual_points) {
            visualPoints.value = output.visual_points
          }
          if (output.image_urls) {
            imageUrls.value = output.image_urls
          }
          if (output.node_metrics) {
            nodeMetrics.value = output.node_metrics
          }
        },
        // 完成
        onDone: (data) => {
          addStreamLog('done', data, 'approve')
          workflowStatus.value = data.status
          if (data.is_completed) {
            articleContent.value = data.values?.article_content || articleContent.value
            imageUrls.value = data.values?.image_urls || []
            visualPoints.value = data.values?.visual_points || []
            if (data.values?.node_metrics) {
              nodeMetrics.value = data.values.node_metrics
            }
            currentStep.value = 4
            showMessage('工作流已完成！', 'success')
          }
          loading.value = false
        },
        // 错误
        onError: (errorMsg) => {
          console.error('审核通过失败:', errorMsg)
          addStreamLog('error', { message: errorMsg }, 'approve')
          loading.value = false
          currentStep.value = 2
          showMessage(`操作失败: ${errorMsg}`, 'error')
        }
      }, 'updates')  // 使用 updates 模式，不需要 LLM token 流式输出
    } catch (error) {
      loading.value = false
      currentStep.value = 2
      showMessage(`操作失败: ${error.message}`, 'error')
    }
  }

  // 驳回重写 (使用 LangGraph 官方 graph.astream)
  async function handleReject() {
    loading.value = true
    articleContent.value = ''
    const currentFeedback = feedback.value
    feedback.value = ''

    try {
      await streamRejectArticle(threadId.value, currentFeedback, {
        // 恢复事件
        onResume: (data) => {
          addStreamLog('resume', data, 'reject')
        },
        // 开始事件
        onStart: (data) => {
          addStreamLog('start', data, 'reject')
        },
        // 节点开始事件
        onNodeStart: (data) => {
          addStreamLog('node_start', data, 'reject')
        },
        // 节点结束事件
        onNodeEnd: (data) => {
          addStreamLog('node_end', data, 'reject')
        },
        // LLM 开始事件
        onLlmStart: (data) => {
          addStreamLog('llm_start', data, 'reject')
        },
        // LLM token 流式输出
        onLlmToken: (content) => {
          articleContent.value += content
          addStreamLog('llm_token', content, 'reject')
        },
        // LLM 结束事件
        onLlmEnd: (data) => {
          addStreamLog('llm_end', data, 'reject')
        },
        // 节点更新
        onUpdate: (node, output) => {
          console.log('节点更新:', node, output)
          addStreamLog('update', { node, output }, 'reject')
          if (node === 'write_draft' && output.article_content) {
            articleContent.value = output.article_content
          }
          if (output.node_metrics) {
            nodeMetrics.value = output.node_metrics
          }
        },
        // 完成
        onDone: (data) => {
          addStreamLog('done', data, 'reject')
          workflowStatus.value = data.status
          interruptInfo.value = data.interrupt_info
          if (data.values?.article_content) {
            articleContent.value = data.values.article_content
          }
          if (data.values?.node_metrics) {
            nodeMetrics.value = data.values.node_metrics
          }
          loading.value = false
          showMessage('文章已重写，请重新审核', 'info')
        },
        // 错误
        onError: (errorMsg) => {
          console.error('驳回重写失败:', errorMsg)
          addStreamLog('error', { message: errorMsg }, 'reject')
          loading.value = false
          showMessage(`操作失败: ${errorMsg}`, 'error')
        }
      }, 'events')  // 使用 events 模式获取 LLM token 流式输出
    } catch (error) {
      loading.value = false
      showMessage(`操作失败: ${error.message}`, 'error')
    }
  }

  // 重置
  function handleReset() {
    currentStep.value = 0
    threadId.value = ''
    workflowStatus.value = ''
    interruptInfo.value = null
    topicDirection.value = ''
    generatedTopics.value = []
    selectedTopic.value = ''
    streamingTopicsText.value = ''
    articleContent.value = ''
    feedback.value = ''
    imageUrls.value = []
    visualPoints.value = []
    nodeMetrics.value = []
    showMessage('')
  }

  // 新建工作流
  function handleNewWorkflow() {
    handleReset()
    fetchThreadList()
  }

  // 获取历史记录列表
  async function fetchThreadList() {
    loadingThreads.value = true
    try {
      const result = await getAllThreads()
      threadList.value = result.threads || []
    } catch (error) {
      console.error('获取历史记录失败:', error)
    } finally {
      loadingThreads.value = false
    }
  }

  // 切换到指定的工作流
  async function handleSwitchThread(targetThreadId) {
    if (targetThreadId === threadId.value) return

    loading.value = true

    try {
      const state = await getWorkflowState(targetThreadId)

      // 更新状态
      threadId.value = targetThreadId
      workflowStatus.value = state.status
      interruptInfo.value = state.interrupt_info

      // 更新数据
      const values = state.values || {}
      topicDirection.value = values.topic_direction || ''
      generatedTopics.value = values.generated_topics || []
      selectedTopic.value = values.selected_topic || ''
      articleContent.value = values.article_content || ''
      imageUrls.value = values.image_urls || []
      visualPoints.value = values.visual_points || []
      feedback.value = ''

      // 清空临时状态
      streamingTopicsText.value = ''

      // 从 state.node_metrics 或 values.node_metrics 获取指标
      // 注意：后端返回的 node_metrics 可能是 NodeMetricInfo 对象数组
      const rawMetrics = state.node_metrics || values.node_metrics || []
      // 确保转换为普通对象数组
      nodeMetrics.value = rawMetrics.map(m => ({
        node_name: m.node_name || '',
        duration_ms: m.duration_ms || 0,
        input_tokens: m.input_tokens || 0,
        output_tokens: m.output_tokens || 0,
        total_tokens: m.total_tokens || 0,
        start_time: m.start_time || '',
        end_time: m.end_time || '',
        model: m.model || ''
      }))

      // 根据状态判断当前步骤
      currentStep.value = determineCurrentStep(state)

      showMessage('已切换到历史工作流', 'success')
    } catch (error) {
      showMessage(`切换失败: ${error.response?.data?.detail || error.message}`, 'error')
    } finally {
      loading.value = false
    }
  }

  // 根据状态判断当前步骤
  function determineCurrentStep(state) {
    const values = state.values || {}
    const interruptInfo = state.interrupt_info
    const isCompleted = state.is_completed

    // 已完成
    if (isCompleted) {
      return 4
    }

    // 根据中断信息判断
    if (interruptInfo) {
      const actionRequired = interruptInfo.action_required
      if (actionRequired === 'select_topic') {
        return 1 // 选择选题阶段
      } else if (actionRequired === 'review') {
        return 2 // 审核文章阶段
      }
    }

    // 根据数据判断
    if (values.image_urls && values.image_urls.length > 0) {
      return 4 // 已完成
    }
    if (values.article_content) {
      return 2 // 审核阶段
    }
    if (values.generated_topics && values.generated_topics.length > 0) {
      return 1 // 选题阶段
    }

    return 0 // 初始阶段
  }

  // 删除工作流
  async function handleDeleteThread(targetThreadId) {
    if (!confirm('确定要删除这条历史记录吗？')) return

    try {
      await deleteThread(targetThreadId)

      // 如果删除的是当前工作流，重置状态
      if (targetThreadId === threadId.value) {
        handleReset()
      }

      // 刷新列表
      await fetchThreadList()
      showMessage('删除成功', 'success')
    } catch (error) {
      showMessage(`删除失败: ${error.response?.data?.detail || error.message}`, 'error')
    }
  }

  return {
    // Refs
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
    // Computed
    totalDuration,
    totalTokens,
    // Functions
    handleStart,
    handleSelectTopic,
    handleApprove,
    handleReject,
    handleReset,
    handleNewWorkflow,
    fetchThreadList,
    handleSwitchThread,
    handleDeleteThread,
    determineCurrentStep,
    formatDuration,
    getNodeDisplayName
  }
}
