import { ref } from 'vue'
import {
  listMcpPresets,
  listMcpServers,
  createMcpServer,
  refreshMcpServer,
  listMcpServerTools,
  updateMcpServerTool
} from '../api.js'

export function useMcpServers({ showMessage, loadAgentTools }) {
  const mcpLoading = ref(false)
  const mcpPresets = ref([])
  const mcpServers = ref([])
  const mcpTools = ref([])
  const selectedMcpServerId = ref('')
  const mcpForm = ref({
    name: '',
    transport: 'stdio',
    command: '',
    url: '',
    env: {}
  })

  async function loadMcpPresets() {
    try {
      mcpPresets.value = await listMcpPresets()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载外部能力预设失败', 'error')
    }
  }

  async function loadMcpServers() {
    mcpLoading.value = true
    try {
      mcpServers.value = await listMcpServers()
      if (!selectedMcpServerId.value && mcpServers.value.length > 0) {
        selectedMcpServerId.value = mcpServers.value[0].id
        await loadMcpTools(selectedMcpServerId.value)
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载外部工具连接失败', 'error')
    } finally {
      mcpLoading.value = false
    }
  }

  async function loadMcpTools(serverId) {
    if (!serverId) return
    mcpTools.value = await listMcpServerTools(serverId)
  }

  function applyMcpPreset(preset) {
    if (!preset) return
    mcpForm.value = {
      name: preset.name,
      transport: preset.transport,
      command: preset.command || '',
      url: preset.url || '',
      env: Object.fromEntries((preset.env_keys || []).map(key => [key, '']))
    }
  }

  function updateMcpEnv(key, value) {
    mcpForm.value = {
      ...mcpForm.value,
      env: {
        ...(mcpForm.value.env || {}),
        [key]: value
      }
    }
  }

  async function handleCreateMcpServer() {
    if (!mcpForm.value.name.trim()) return
    mcpLoading.value = true
    try {
      const server = await createMcpServer({
        name: mcpForm.value.name.trim(),
        transport: mcpForm.value.transport,
        command: mcpForm.value.transport === 'stdio' ? mcpForm.value.command.trim() : '',
        url: mcpForm.value.transport === 'stdio' ? '' : mcpForm.value.url.trim(),
        env: mcpForm.value.env || {}
      })
      selectedMcpServerId.value = server.id
      mcpForm.value = { name: '', transport: 'stdio', command: '', url: '', env: {} }
      await loadMcpServers()
      await loadMcpTools(server.id)
      showMessage('外部工具连接已添加', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '添加外部工具连接失败', 'error')
    } finally {
      mcpLoading.value = false
    }
  }

  async function handleSelectMcpServer(serverId) {
    selectedMcpServerId.value = serverId
    mcpLoading.value = true
    try {
      await loadMcpTools(serverId)
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载连接能力失败', 'error')
    } finally {
      mcpLoading.value = false
    }
  }

  async function handleRefreshMcpServer(serverId) {
    mcpLoading.value = true
    try {
      const server = await refreshMcpServer(serverId)
      await loadMcpServers()
      await loadMcpTools(server.id)
      await loadAgentTools()
      showMessage(server.status === 'active' ? '连接能力刷新完成' : `连接刷新失败：${server.last_error}`, server.status === 'active' ? 'success' : 'error')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '刷新外部工具连接失败', 'error')
    } finally {
      mcpLoading.value = false
    }
  }

  async function handleToggleMcpTool(tool) {
    if (!selectedMcpServerId.value) return
    mcpLoading.value = true
    try {
      await updateMcpServerTool(selectedMcpServerId.value, tool.id, {
        is_enabled: !tool.is_enabled,
        requires_approval: true,
        risk_level: tool.risk_level || 'medium'
      })
      await loadMcpTools(selectedMcpServerId.value)
      await loadAgentTools()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '更新连接能力失败', 'error')
    } finally {
      mcpLoading.value = false
    }
  }

  return {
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
  }
}
