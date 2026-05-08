import { ref, watch } from 'vue'
import {
  listCampaigns,
  createCampaign,
  listContentPieces,
  createContentPiece,
  createMetricSnapshot,
  getContentPerformance
} from '../api.js'

export function useOperations({ showMessage, getAgentRunId, loadMemoriesCallback }) {
  const opsLoading = ref(false)
  const campaigns = ref([])
  const contentPieces = ref([])
  const selectedCampaignId = ref('')
  const selectedContentPieceId = ref('')
  const contentPerformance = ref(null)
  const campaignForm = ref({
    name: '',
    objective: ''
  })
  const contentForm = ref({
    title: '',
    platform: 'xiaohongshu'
  })
  const metricForm = ref({
    impressions: 0,
    likes: 0,
    saves: 0,
    comments: 0,
    shares: 0,
    conversions: 0
  })

  watch(selectedContentPieceId, (newVal) => {
    if (newVal) {
      loadContentPerformance(newVal)
    } else {
      contentPerformance.value = null
    }
  })

  async function loadOperationsData() {
    opsLoading.value = true
    try {
      const [campaignResult, contentResult] = await Promise.all([
        listCampaigns(),
        listContentPieces()
      ])
      campaigns.value = campaignResult
      contentPieces.value = contentResult
      if (!selectedCampaignId.value && campaigns.value.length > 0) {
        selectedCampaignId.value = campaigns.value[0].id
      }
      if (!selectedContentPieceId.value && contentPieces.value.length > 0) {
        selectedContentPieceId.value = contentPieces.value[0].id
      }
      if (selectedContentPieceId.value) {
        await loadContentPerformance(selectedContentPieceId.value)
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载运营数据失败', 'error')
    } finally {
      opsLoading.value = false
    }
  }

  async function loadContentPerformance(contentPieceId) {
    try {
      contentPerformance.value = await getContentPerformance(contentPieceId)
    } catch {
      contentPerformance.value = null
    }
  }

  async function handleCreateCampaign() {
    if (!campaignForm.value.name.trim()) return
    opsLoading.value = true
    try {
      const campaign = await createCampaign({
        name: campaignForm.value.name.trim(),
        objective: campaignForm.value.objective.trim()
      })
      selectedCampaignId.value = campaign.id
      campaignForm.value = { name: '', objective: '' }
      await loadOperationsData()
      showMessage('运营活动已创建', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '创建运营活动失败', 'error')
    } finally {
      opsLoading.value = false
    }
  }

  async function handleCreateContentPiece() {
    if (!contentForm.value.title.trim()) return
    opsLoading.value = true
    try {
      const content = await createContentPiece({
        title: contentForm.value.title.trim(),
        platform: contentForm.value.platform.trim(),
        campaign_id: selectedCampaignId.value || null,
        agent_run_id: getAgentRunId ? getAgentRunId() : null,
        status: 'draft'
      })
      selectedContentPieceId.value = content.id
      selectedCampaignId.value = content.campaign_id || selectedCampaignId.value
      contentForm.value = { title: '', platform: 'xiaohongshu' }
      await loadOperationsData()
      showMessage('内容记录已创建', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '创建内容记录失败', 'error')
    } finally {
      opsLoading.value = false
    }
  }

  async function handleCreateMetricSnapshot() {
    if (!selectedContentPieceId.value) return
    opsLoading.value = true
    try {
      await createMetricSnapshot(selectedContentPieceId.value, {
        impressions: Number(metricForm.value.impressions || 0),
        likes: Number(metricForm.value.likes || 0),
        saves: Number(metricForm.value.saves || 0),
        comments: Number(metricForm.value.comments || 0),
        shares: Number(metricForm.value.shares || 0),
        conversions: Number(metricForm.value.conversions || 0)
      })
      metricForm.value = { impressions: 0, likes: 0, saves: 0, comments: 0, shares: 0, conversions: 0 }
      await loadContentPerformance(selectedContentPieceId.value)
      if (loadMemoriesCallback) {
        await loadMemoriesCallback()
      }
      showMessage('指标已写入', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '写入指标失败', 'error')
    } finally {
      opsLoading.value = false
    }
  }

  return {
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
  }
}
