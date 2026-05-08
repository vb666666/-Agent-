import { ref, computed, nextTick } from 'vue'

export function useStreamLog() {
  // 流式日志状态
  const streamLogOpen = ref(true)
  const streamLogs = ref([])
  const streamLogList = ref(null)

  // 日志统计
  const tokenCount = computed(() => {
    return streamLogs.value.filter(log => log.type === 'llm_token').length
  })

  const updateCount = computed(() => {
    return streamLogs.value.filter(log => log.type === 'update').length
  })

  // 添加日志
  function addStreamLog(type, data, source = '') {
    const now = new Date()
    const time = now.toLocaleTimeString('zh-CN', {
      hour12: false,
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      fractionalSecondDigits: 3
    })

    const log = {
      type,
      time,
      source,
      ...(type === 'llm_token' ? { content: data } : { data, message: getLogMessage(type, data) })
    }

    streamLogs.value.push(log)

    // 限制日志数量，避免内存溢出
    if (streamLogs.value.length > 500) {
      streamLogs.value = streamLogs.value.slice(-400)
    }

    // 自动滚动到底部
    nextTick(() => {
      if (streamLogList.value) {
        streamLogList.value.scrollTop = streamLogList.value.scrollHeight
      }
    })
  }

  // 获取日志描述消息
  function getLogMessage(type, data) {
    const messages = {
      'init': `工作流初始化 - Thread ID: ${data?.thread_id || ''}`,
      'start': `开始执行 - 模式: ${data?.stream_mode || ''}`,
      'resume': `恢复工作流 - 操作: ${data?.action || ''}`,
      'update': `节点更新 - ${data?.node || ''}`,
      'state': '状态快照更新',
      'node_start': `节点开始 - ${data?.node || ''}`,
      'node_end': `节点结束 - ${data?.node || ''}`,
      'llm_start': `LLM 开始调用 - ${data?.model || ''}`,
      'llm_end': `LLM 调用结束`,
      'done': `执行完成 - 状态: ${data?.status || ''}`,
      'error': `错误: ${data?.message || data || ''}`
    }
    return messages[type] || type
  }

  // 格式化日志数据
  function formatLogData(data) {
    if (!data) return ''
    try {
      // 对于大数据进行截断
      const str = JSON.stringify(data, null, 2)
      if (str.length > 1000) {
        return str.substring(0, 1000) + '\n... (数据已截断)'
      }
      return str
    } catch (e) {
      return String(data)
    }
  }

  // 清空日志
  function clearStreamLogs() {
    streamLogs.value = []
  }

  return {
    streamLogOpen,
    streamLogs,
    streamLogList,
    tokenCount,
    updateCount,
    addStreamLog,
    getLogMessage,
    formatLogData,
    clearStreamLogs
  }
}
