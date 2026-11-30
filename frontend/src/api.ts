export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = sessionStorage.getItem('ev_access_token')
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const response = await fetch(`${import.meta.env.VITE_API_BASE_URL ?? ''}${path}`, {
    ...options,
    headers,
  })
  if (!response.ok) {
    let message = `请求失败（${response.status}）`
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') message = body.detail
      if (Array.isArray(body.detail)) message = '请求参数不正确，请检查后重试'
    } catch {
    }
    if (response.status === 401 && path !== '/api/auth/login' && token
      && sessionStorage.getItem('ev_access_token') === token) {
      sessionStorage.removeItem('ev_access_token')
      if (typeof window !== 'undefined') window.dispatchEvent(new Event('ev-session-expired'))
    }
    throw new ApiError(response.status, message)
  }
  return response.json() as Promise<T>
}
