import { ref, onMounted, onUnmounted } from 'vue'
import {
  login,
  register,
  logout,
  isLoggedIn as checkLoggedIn,
  getCurrentUser
} from '../api.js'

export function useAuth(onLogoutCallback) {
  const isLoggedIn = ref(false)
  const isLoginMode = ref(true)
  const authLoading = ref(false)
  const authError = ref('')
  const currentUsername = ref('')
  const authForm = ref({
    username: '',
    password: ''
  })

  // 检查登录状态
  async function checkAuth() {
    if (checkLoggedIn()) {
      try {
        const user = await getCurrentUser()
        currentUsername.value = user.username
        isLoggedIn.value = true
      } catch (e) {
        isLoggedIn.value = false
      }
    }
  }

  // 处理登录/注册
  async function handleAuth() {
    authError.value = ''
    authLoading.value = true

    try {
      if (isLoginMode.value) {
        // 登录
        await login(authForm.value.username, authForm.value.password)
        const user = await getCurrentUser()
        currentUsername.value = user.username
        isLoggedIn.value = true
        // 清空表单
        authForm.value = { username: '', password: '' }
      } else {
        // 注册
        await register(authForm.value.username, authForm.value.password)
        // 注册成功后自动登录
        await login(authForm.value.username, authForm.value.password)
        const user = await getCurrentUser()
        currentUsername.value = user.username
        isLoggedIn.value = true
        // 清空表单
        authForm.value = { username: '', password: '' }
      }
    } catch (e) {
      authError.value = e.response?.data?.detail || e.message || '操作失败'
    } finally {
      authLoading.value = false
    }
  }

  // 登出
  function handleLogout() {
    logout()
    isLoggedIn.value = false
    currentUsername.value = ''
    // 调用外部回调（如重置工作流状态）
    if (onLogoutCallback) {
      onLogoutCallback()
    }
  }

  // 监听 401 事件
  function onAuthLogout() {
    isLoggedIn.value = false
    currentUsername.value = ''
  }

  onMounted(() => {
    checkAuth()
    window.addEventListener('auth:logout', onAuthLogout)
  })

  onUnmounted(() => {
    window.removeEventListener('auth:logout', onAuthLogout)
  })

  return {
    isLoggedIn,
    isLoginMode,
    authLoading,
    authError,
    currentUsername,
    authForm,
    checkAuth,
    handleAuth,
    handleLogout
  }
}
