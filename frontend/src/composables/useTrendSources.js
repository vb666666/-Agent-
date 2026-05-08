import { ref } from 'vue'
import {
  listTrendSources,
  createTrendSource,
  updateTrendSource,
  deleteTrendSource
} from '../api.js'

export function useTrendSources({ showMessage }) {
  const trendSourceLoading = ref(false)
  const trendSources = ref([])
  const trendSourceForm = ref({
    name: '',
    source_type: 'rss',
    platform: 'auto',
    url: ''
  })

  async function loadTrendSources() {
    trendSourceLoading.value = true
    try {
      trendSources.value = await listTrendSources()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载数据来源失败', 'error')
    } finally {
      trendSourceLoading.value = false
    }
  }

  async function handleCreateTrendSource() {
    if (!trendSourceForm.value.name.trim()) return
    trendSourceLoading.value = true
    try {
      await createTrendSource({
        name: trendSourceForm.value.name.trim(),
        source_type: trendSourceForm.value.source_type,
        platform: trendSourceForm.value.platform,
        url: trendSourceForm.value.url.trim(),
        headers: {},
        params: {},
        metadata: {}
      })
      trendSourceForm.value = { name: '', source_type: 'rss', platform: 'auto', url: '' }
      await loadTrendSources()
      showMessage('数据来源已添加', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '添加数据来源失败', 'error')
    } finally {
      trendSourceLoading.value = false
    }
  }

  async function handleToggleTrendSource(source) {
    trendSourceLoading.value = true
    try {
      await updateTrendSource(source.id, {
        status: source.status === 'active' ? 'disabled' : 'active'
      })
      await loadTrendSources()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '更新数据来源失败', 'error')
    } finally {
      trendSourceLoading.value = false
    }
  }

  async function handleDeleteTrendSource(source) {
    trendSourceLoading.value = true
    try {
      await deleteTrendSource(source.id)
      await loadTrendSources()
      showMessage('数据来源已停用', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '停用数据来源失败', 'error')
    } finally {
      trendSourceLoading.value = false
    }
  }

  return {
    trendSourceLoading,
    trendSources,
    trendSourceForm,
    loadTrendSources,
    handleCreateTrendSource,
    handleToggleTrendSource,
    handleDeleteTrendSource
  }
}
