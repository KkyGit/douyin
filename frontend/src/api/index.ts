import axios, { type AxiosRequestConfig } from 'axios'

const instance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE || '',
  timeout: 30000,
})

instance.interceptors.response.use(
  (resp) => resp.data,
  (err) => {
    console.error('[API]', err)
    return Promise.reject(err)
  }
)

// 响应拦截器返回 resp.data，因此重写方法签名使 get/post/put/delete 直接返回 Promise<T>
interface TypedApi {
  get<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T>
  post<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T>
  put<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T>
  delete<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<T>
  patch<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T>
}

export const api = instance as unknown as TypedApi
