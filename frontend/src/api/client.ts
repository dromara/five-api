import axios from 'axios'
import { useAuthStore } from '@/stores/auth'
import router from '@/router'

// The login travels in an HttpOnly cookie. The server accepts it for writes only with this header.
const client = axios.create({ baseURL: '/api', headers: { 'X-Five-Console': '1' } })

client.interceptors.response.use(
  (res) => res,
  (err) => {
    const auth = useAuthStore()
    // Before the profile loads, the router guard and the login form handle 401 themselves.
    if (err.response?.status === 401 && auth.profileLoaded) {
      auth.logout()
      router.push('/login')
    } else if (err.response?.status === 403 && err.response.data?.detail === 'Password change required') {
      useAuthStore().mustChangePassword = true
      router.push('/password')
    }
    return Promise.reject(err)
  }
)

export default client
