import { ref } from 'vue'

const currentUser = ref(null)
const isAuthenticated = ref(false)
const accessToken = ref(null)

export function useAuthStore() {
  const login = (user, token) => {
    currentUser.value = user
    accessToken.value = token || null
    isAuthenticated.value = true
    sessionStorage.setItem('currentUser', JSON.stringify(user))
    sessionStorage.setItem('accessToken', accessToken.value)
  }

  const logout = () => {
    currentUser.value = null
    accessToken.value = null
    isAuthenticated.value = false
    sessionStorage.removeItem('currentUser')
    sessionStorage.removeItem('accessToken')
  }

  const isStaff = () => {
    return currentUser.value?.is_staff === true
  }

  const getCurrentUser = () => {
    return currentUser.value
  }

  // Recupera utente da sessionStorage all'avvio
  const restoreSession = () => {
    const savedUser = sessionStorage.getItem('currentUser')
    const savedToken = sessionStorage.getItem('accessToken')
    if (savedUser) {
      try {
        const user = JSON.parse(savedUser)
        currentUser.value = user
        accessToken.value = savedToken || null
        isAuthenticated.value = true
      } catch (e) {
        sessionStorage.removeItem('currentUser')
        sessionStorage.removeItem('accessToken')
      }
    }
  }

  return {
    currentUser,
    accessToken,
    isAuthenticated,
    login,
    logout,
    isStaff,
    getCurrentUser,
    restoreSession
  }
}