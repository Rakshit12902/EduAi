import axios from 'axios'
import { supabase } from '@/lib/supabase'

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
).replace(/\/+$/, '')

/** Build a full backend API URL from a relative path (e.g. '/api/v1/chats/'). */
export function apiUrl(path: string): string {
  const normalized = path.startsWith('/') ? path : `/${path}`
  return `${API_BASE_URL}${normalized}`
}

/** Return the active Supabase access token, or null when signed out. */
export async function getAccessToken(): Promise<string | null> {
  const {
    data: { session },
  } = await supabase.auth.getSession()
  return session?.access_token ?? null
}

/** Return an Authorization header object when a session exists, or null otherwise. */
export async function getAuthHeaders(
  extra?: Record<string, string>
): Promise<Record<string, string> | null> {
  const token = await getAccessToken()
  if (!token) return null
  return {
    Authorization: `Bearer ${token}`,
    ...extra,
  }
}

/** Extract a safe human-readable error message from an Axios/Fetch/Error object. */
export function extractApiErrorMessage(err: unknown, fallback: string): string {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail
    if (typeof detail === 'string' && detail.trim()) {
      return detail
    }
    if (typeof err.message === 'string' && err.message.trim()) {
      return err.message
    }
  } else if (err instanceof Error && err.message.trim()) {
    return err.message
  }
  return fallback
}
