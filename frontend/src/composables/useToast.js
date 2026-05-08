import { ref } from 'vue'

export function useToast() {
  const message = ref('')
  const messageType = ref('info')
  let timer = null

  function showMessage(msg, type = 'info') {
    message.value = msg
    messageType.value = type
    if (timer) {
      clearTimeout(timer)
    }
    timer = setTimeout(() => {
      message.value = ''
      timer = null
    }, 5000)
  }

  return {
    message,
    messageType,
    showMessage
  }
}
