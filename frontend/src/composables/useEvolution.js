import { ref, computed } from 'vue'
import {
  listEvolutionCandidates,
  generateEvolutionCandidatesFromMemories,
  approveEvolutionCandidate,
  rejectEvolutionCandidate,
  publishEvolutionCandidate,
  getEvolutionCandidateImpact,
  getEvolutionCandidateLineage,
  createEvolutionCandidateExperiments,
  startEvolutionCandidateExperiment,
  reviewEvolutionCandidateExperiments,
  createCandidateFromExperimentReview
} from '../api.js'
import { getRunStatusLabel } from '../utils/formatters.js'

export function useEvolution({ showMessage, loadAgentRuns, loadAgentRunDetails, loadSkills }) {
  const evolutionLoading = ref(false)
  const evolutionCandidates = ref([])
  const evolutionImpact = ref(null)
  const evolutionImpactLoadingId = ref('')
  const evolutionLineage = ref(null)
  const evolutionLineageLoadingId = ref('')
  const evolutionExperimentLoadingId = ref('')
  const evolutionExperimentStartLoadingId = ref('')
  const evolutionExperimentReviewLoadingId = ref('')
  const evolutionReviewCandidateLoadingId = ref('')

  const actionableEvolutionCandidates = computed(() => {
    return evolutionCandidates.value
      .filter(candidate => ['candidate', 'approved', 'published'].includes(candidate.status))
      .slice(0, 8)
  })

  async function loadEvolutionCandidates() {
    evolutionLoading.value = true
    try {
      evolutionCandidates.value = await listEvolutionCandidates()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载优化建议失败', 'error')
    } finally {
      evolutionLoading.value = false
    }
  }

  async function handleLoadEvolutionImpact(candidateId) {
    evolutionImpactLoadingId.value = candidateId
    try {
      evolutionImpact.value = await getEvolutionCandidateImpact(candidateId)
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载效果追踪失败', 'error')
    } finally {
      evolutionImpactLoadingId.value = ''
    }
  }

  async function handleLoadEvolutionLineage(candidateId) {
    evolutionLineageLoadingId.value = candidateId
    try {
      evolutionLineage.value = await getEvolutionCandidateLineage(candidateId)
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载依赖链失败', 'error')
    } finally {
      evolutionLineageLoadingId.value = ''
    }
  }

  async function handleCreateEvolutionExperiments(candidateId) {
    evolutionExperimentLoadingId.value = candidateId
    try {
      const runs = await createEvolutionCandidateExperiments(candidateId, 3)
      evolutionImpact.value = await getEvolutionCandidateImpact(candidateId)
      if (loadAgentRuns) {
        await loadAgentRuns()
      }
      showMessage(`已生成 ${runs.length} 个测试任务草稿`, 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '生成测试任务失败', 'error')
    } finally {
      evolutionExperimentLoadingId.value = ''
    }
  }

  async function handleStartEvolutionExperiment(candidateId, runId) {
    evolutionExperimentStartLoadingId.value = runId
    try {
      const run = await startEvolutionCandidateExperiment(candidateId, runId)
      evolutionImpact.value = await getEvolutionCandidateImpact(candidateId)
      if (loadAgentRuns) {
        await loadAgentRuns()
      }
      if (loadAgentRunDetails) {
        await loadAgentRunDetails(run.id)
      }
      showMessage(`测试任务已启动，当前状态：${getRunStatusLabel(run.status)}`, 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '启动测试任务失败', 'error')
    } finally {
      evolutionExperimentStartLoadingId.value = ''
    }
  }

  async function handleReviewEvolutionExperiments(candidateId) {
    evolutionExperimentReviewLoadingId.value = candidateId
    try {
      await reviewEvolutionCandidateExperiments(candidateId)
      evolutionImpact.value = await getEvolutionCandidateImpact(candidateId)
      await loadEvolutionCandidates()
      showMessage('AI 测试复盘已保存为建议，未自动发布或回滚', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || 'AI 测试复盘失败', 'error')
    } finally {
      evolutionExperimentReviewLoadingId.value = ''
    }
  }

  async function handleCreateCandidateFromExperimentReview(candidateId) {
    evolutionReviewCandidateLoadingId.value = candidateId
    try {
      const result = await createCandidateFromExperimentReview(candidateId)
      await loadEvolutionCandidates()
      showMessage(result.reason || (result.created ? '已从复盘建议创建候选' : '候选已存在'), result.created ? 'success' : 'info')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '从复盘建议创建候选失败', 'error')
    } finally {
      evolutionReviewCandidateLoadingId.value = ''
    }
  }

  async function handleGenerateEvolutionCandidates() {
    evolutionLoading.value = true
    try {
      const created = await generateEvolutionCandidatesFromMemories(8)
      await loadEvolutionCandidates()
      if (created.length === 0) {
        showMessage('没有新的优化建议，可能已生成过或暂无已生效经验', 'info')
      } else {
        showMessage(`已生成 ${created.length} 条优化建议`, 'success')
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '生成优化建议失败', 'error')
    } finally {
      evolutionLoading.value = false
    }
  }

  async function handleApproveEvolutionCandidate(candidateId) {
    evolutionLoading.value = true
    try {
      await approveEvolutionCandidate(candidateId)
      await loadEvolutionCandidates()
      showMessage('优化建议已采纳，发布为运营规则后才会生效', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '采纳优化建议失败', 'error')
    } finally {
      evolutionLoading.value = false
    }
  }

  async function handleRejectEvolutionCandidate(candidateId) {
    evolutionLoading.value = true
    try {
      await rejectEvolutionCandidate(candidateId)
      await loadEvolutionCandidates()
      showMessage('优化建议已忽略', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '忽略优化建议失败', 'error')
    } finally {
      evolutionLoading.value = false
    }
  }

  async function handlePublishEvolutionCandidate(candidateId) {
    evolutionLoading.value = true
    try {
      await publishEvolutionCandidate(candidateId)
      await loadEvolutionCandidates()
      await handleLoadEvolutionImpact(candidateId)
      if (loadSkills) {
        await loadSkills()
      }
      showMessage('优化建议已发布为运营规则，运行时暂不自动套用', 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '发布优化建议失败', 'error')
    } finally {
      evolutionLoading.value = false
    }
  }

  return {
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
  }
}
