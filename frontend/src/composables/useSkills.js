import { ref, computed } from 'vue'
import {
  listSkills,
  listSkillVersions,
  getSkillVersionEvaluation,
  generateSkillEvolutionCandidate,
  publishSkillVersion
} from '../api.js'

export function useSkills({ showMessage, loadEvolutionCandidates }) {
  const skillLoading = ref(false)
  const skills = ref([])
  const selectedSkillId = ref('')
  const skillVersions = ref([])
  const skillVersionEvaluation = ref(null)

  const selectedSkill = computed(() => {
    return skills.value.find(skill => skill.id === selectedSkillId.value) || null
  })

  async function loadSkills() {
    skillLoading.value = true
    try {
      skills.value = await listSkills()
      if (!skills.value.some(skill => skill.id === selectedSkillId.value)) {
        selectedSkillId.value = ''
      }
      if (!selectedSkillId.value && skills.value.length > 0) {
        selectedSkillId.value = skills.value[0].id
      }
      if (selectedSkillId.value) {
        await loadSkillVersionsForSelected()
      }
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载运营规则失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  async function loadSkillVersionsForSelected() {
    if (!selectedSkillId.value) return
    skillVersions.value = await listSkillVersions(selectedSkillId.value)
    if (
      skillVersionEvaluation.value &&
      !skillVersions.value.some(version => version.id === skillVersionEvaluation.value.version_id)
    ) {
      skillVersionEvaluation.value = null
    }
  }

  async function handleSelectSkill(skillId) {
    selectedSkillId.value = skillId
    skillVersionEvaluation.value = null
    skillLoading.value = true
    try {
      await loadSkillVersionsForSelected()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载运营规则版本失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  async function handleRefreshSkillVersions() {
    skillLoading.value = true
    try {
      await loadSkillVersionsForSelected()
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '刷新运营规则版本失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  async function handleLoadSkillVersionEvaluation(version) {
    if (!selectedSkillId.value || !version?.id) return
    skillLoading.value = true
    try {
      skillVersionEvaluation.value = await getSkillVersionEvaluation(selectedSkillId.value, version.id)
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '加载运营规则效果失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  async function handleGenerateSkillEvolutionCandidate() {
    if (!selectedSkillId.value || !skillVersionEvaluation.value?.version_id) return
    skillLoading.value = true
    try {
      const result = await generateSkillEvolutionCandidate(
        selectedSkillId.value,
        skillVersionEvaluation.value.version_id
      )
      await loadEvolutionCandidates()
      showMessage(result.reason || '运营规则优化建议处理完成', result.created ? 'success' : 'info')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '生成优化建议失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  async function handlePublishSkillVersion(version) {
    if (!selectedSkillId.value || !version?.id) return
    skillLoading.value = true
    try {
      await publishSkillVersion(selectedSkillId.value, version.id)
      await loadSkillVersionsForSelected()
      if (skillVersionEvaluation.value?.version_id === version.id) {
        skillVersionEvaluation.value = await getSkillVersionEvaluation(selectedSkillId.value, version.id)
      }
      showMessage(`已发布 ${selectedSkill.value?.key || '运营规则'} v${version.version}`, 'success')
    } catch (error) {
      showMessage(error.response?.data?.detail || error.message || '发布运营规则版本失败', 'error')
    } finally {
      skillLoading.value = false
    }
  }

  return {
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
  }
}
