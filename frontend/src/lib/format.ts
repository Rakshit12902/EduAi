import type { User } from '@supabase/supabase-js'

/** Derive a concise first name for greeting badges from a Supabase User object. */
export function getUserDisplayName(
  user: Pick<User, 'user_metadata' | 'email'> | null | undefined,
  fallback = 'Rakshit'
): string {
  const fullName = user?.user_metadata?.full_name
  if (typeof fullName === 'string' && fullName.trim()) {
    return fullName.trim().split(/\s+/)[0]
  }
  if (user?.email) {
    const namePart = user.email.split('@')[0]
    if (namePart) {
      return namePart.charAt(0).toUpperCase() + namePart.slice(1)
    }
  }
  return fallback
}

/** Format an ISO timestamp into a compact relative label for sidebars and lists. */
export function formatRelativeTime(
  dateString?: string | null,
  options?: { compact?: boolean; fallback?: string }
): string {
  const compact = options?.compact ?? false
  const fallback = options?.fallback ?? (compact ? 'Recent' : 'Just now')
  if (!dateString) return fallback

  const parsed = new Date(dateString)
  if (Number.isNaN(parsed.getTime())) return fallback

  const diffMins = Math.floor((Date.now() - parsed.getTime()) / 60000)
  if (compact) {
    if (diffMins < 2) return 'Just now'
    if (diffMins < 60) return `${diffMins}m ago`
    const diffHours = Math.floor(diffMins / 60)
    if (diffHours < 24) return `${diffHours}h ago`
    const diffDays = Math.floor(diffHours / 24)
    if (diffDays === 1) return 'Yesterday'
    if (diffDays < 7) return `${diffDays}d ago`
    const currentYear = new Date().getFullYear()
    return parsed.toLocaleDateString(undefined, {
      month: 'short',
      day: 'numeric',
      year: parsed.getFullYear() !== currentYear ? 'numeric' : undefined,
    })
  }

  if (diffMins < 5) return 'Just now'
  if (diffMins < 60) return `${diffMins} mins ago`
  const diffHours = Math.floor(diffMins / 60)
  if (diffHours < 24) return `${diffHours} ${diffHours === 1 ? 'hour' : 'hours'} ago`
  const diffDays = Math.floor(diffHours / 24)
  return `${diffDays} ${diffDays === 1 ? 'day' : 'days'} ago`
}
