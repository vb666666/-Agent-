import { ref, computed } from 'vue'
import {
  listMemories,
  approveMemory,
  rejectMemory,
  expireMemory
} from '../api.js'
import {
  getMemoryScopeType,
  getMemoryScopeLabel,
  getMemoryScopeOrder
} from '../utils/formatters.js'

export function useMemory({ showMessage }) {
  const memoryLoading = ref(false)
  const memories = ref([])
  const memoryScopeFilter = ref('all')
  const approvedMemoryScopeFilter = ref('all')

  const memoryScopeFilters = [
    { value: 'all', label: '全部' },
    { value: 'user', label: '用户' },
    { value: 'campaign', label: '活动' },
    { value: 'content_piece', label: '内容' },
    { value: 'other', label: '其他' }
  ]

  const memoryCandidates = computed(() => {
    return memories.value.filter(memory => memory.review_status === 'candidate')
  })

  const approvedMemories = computed(() => {
    return memories.value.filter(memory => memory.review_status === 'approved')
  })

  const memoryCandidateScopeCounts = computed(() => {
    return countMemoriesByScope(memoryCandidates.value)
  })

  const approvedMemoryScopeCounts = computed(() => {
    return countMemoriesByScope(approvedMemories.value)
  })

  const filteredMemoryCandidates = computed(() => {
    if (memoryScopeFilter.value === 'all') return memoryCandidates.value
    return memoryCandidates.value.filter(memory => getMemoryScopeType(memory.scope) === memoryScopeFilter.value)
  })

  const filteredApprovedMemories = computed(() => {
    if (approvedMemoryScopeFilter.value === 'all') return approvedMemories.value
    return approvedMemories.value.filter(memory => getMemoryScopeType(memory.scope) === approvedMemoryScopeFilter.value)
  })

  const groupedMemoryCandidates = computed(() => {
    return groupMemoriesByScope(filteredMemoryCandidates.value)
  })

  const groupedApprovedMemories = computed(() => {
    return groupMemoriesByScope(filteredApprovedMemories.value)
  })

  function countMemoriesByScope(items) {
    const counts = { all: items.length, user: 0, campaign: 0, content_piece: 0, other: 0 }
    for (const memory of items) {
      const type = getMemoryScopeType(memory.scope)
      counts[type] = (counts[type] || 0) + 1
    }
    return counts
  }

  function groupMemoriesByScope(items) {
    const groups = new Map()
    for (const memory of items) {
      const key = memory.scope || 'user'
      if (!groups.has(key)) {
        groups.set(key, {
          key,
          label: getMemoryScopeLabel(key),
          order: getMemoryScopeOrder(key),
          items: []
        })
      }
      groups.get(key).items.push(memory)
    }
    return Array.from(groups.values()).sort((left, right) => left.order - right.order || left.label.localeCompare(right.label))
  }

  async function loadMemories() {
    memoryLoading.value = true
    try {
      memories.value = await listMemories()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载经验失败', 'error')
    } finally {
      memoryLoading.value = false
    }
  }

  async function handleApproveMemory(memoryId) {
    memoryLoading.value = true
    try {
      await approveMemory(memoryId)
      await loadMemories()
      showMessage('经验已采纳', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '采纳经验失败', 'error')
    } finally {
      memoryLoading.value = false
    }
  }

  async function handleRejectMemory(memoryId) {
    memoryLoading.value = true
    try {
      await rejectMemory(memoryId)
      await loadMemories()
      showMessage('经验已忽略', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '忽略经验失败', 'error')
    } finally {
      memoryLoading.value = false
    }
  }

  async function handleExpireMemory(memoryId) {
    memoryLoading.value = true
    try {
      await expireMemory(memoryId)
      await loadMemories()
      showMessage('经验已停用', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '停用经验失败', 'error')
    } finally {
      memoryLoading.value = false
    }
  }

  return {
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
  }
}
