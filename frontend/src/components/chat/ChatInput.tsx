'use client'

import { useState, useRef, useEffect } from 'react'
import axios from 'axios'
import { apiUrl, extractApiErrorMessage, getAuthHeaders } from '@/lib/api'
import ModelSelector from '@/components/chat/ModelSelector'
import type { UserAttachment } from '@/components/chat/ChatMessage'

const MAX_VIDEO_POLL_ATTEMPTS = 110
const ALLOWED_YT_HOSTS = new Set(['youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'])

function isLikelyYouTubeUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw)
    if (!['http:', 'https:'].includes(parsed.protocol)) return false
    return ALLOWED_YT_HOSTS.has(parsed.hostname.toLowerCase().replace(/\.$/, ''))
  } catch {
    return false
  }
}

const CHAT_SUGGESTIONS = [
  {
    label: 'Summarize this document',
    prompt: 'Summarize the key points and core concepts from this document.',
    icon: (
      <svg className="w-3.5 h-3.5 text-blue-500" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m0 12.75h7.5m-7.5 3H12M10.5 2.25H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
      </svg>
    ),
  },
  {
    label: 'Explain key points',
    prompt: 'Explain the most critical points and takeaways step-by-step.',
    icon: (
      <svg className="w-3.5 h-3.5 text-indigo-500" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25H12" />
      </svg>
    ),
  },
  {
    label: 'Give me practice questions',
    prompt: 'Generate 5 challenging practice questions based on this material.',
    icon: (
      <svg className="w-3.5 h-3.5 text-purple-500" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M12 18h.008v.008H12V18z" />
      </svg>
    ),
  },
  {
    label: 'Solve this problem',
    prompt: 'Walk me through solving the numerical and theoretical problems from this topic.',
    icon: (
      <svg className="w-3.5 h-3.5 text-emerald-500" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M17.25 6.75L22.5 12l-5.25 5.25m-10.5 0L1.5 12l5.25-5.25m7.5-3l-4.5 16.5" />
      </svg>
    ),
  },
]

interface ChatInputProps {
  chatId: string
  onUploadSuccess?: () => void
  onSendMessage?: (query: string, documentIds: string[], model?: string, attachments?: UserAttachment[]) => void
  disabled?: boolean
  initialModel?: string
  onModelChange?: (model: string) => void
  preferredLanguage?: string
}

export default function ChatInput({ chatId, onUploadSuccess, onSendMessage, disabled, initialModel, onModelChange, preferredLanguage }: ChatInputProps) {
  const [query, setQuery] = useState('')
  const [selectedModel, setSelectedModel] = useState(initialModel || 'gemini-3.8-flash')
  const [isUploading, setIsUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [uploadedFiles, setUploadedFiles] = useState<UserAttachment[]>([])
  const [isVideoOpen, setIsVideoOpen] = useState(false)
  const [videoUrl, setVideoUrl] = useState('')
  const [videoPopoverError, setVideoPopoverError] = useState<string | null>(null)
  const [includeVisuals, setIncludeVisuals] = useState(false)
  const [isSubmittingVideo, setIsSubmittingVideo] = useState(false)
  const [videoStatus, setVideoStatus] = useState<{
    documentId: string
    label: string
    progress: number
    state: 'running' | 'completed' | 'failed'
  } | null>(null)
  
  const fileInputRef = useRef<HTMLInputElement>(null)
  const videoPopoverRef = useRef<HTMLDivElement>(null)
  const videoInputRef = useRef<HTMLInputElement>(null)
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pollRunIdRef = useRef(0)
  const isMountedRef = useRef(true)

  useEffect(() => {
    isMountedRef.current = true
    pollRunIdRef.current += 1
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
    setVideoStatus(null)
    setIsVideoOpen(false)
    setVideoPopoverError(null)
    setIncludeVisuals(false)
    return () => {
      isMountedRef.current = false
      pollRunIdRef.current += 1
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current)
        pollTimerRef.current = null
      }
    }
  }, [chatId])

  useEffect(() => {
    function handleOutsideClick(event: MouseEvent) {
      if (videoPopoverRef.current && !videoPopoverRef.current.contains(event.target as Node)) {
        setIsVideoOpen(false)
      }
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        setIsVideoOpen(false)
      }
    }
    if (isVideoOpen) {
      document.addEventListener('mousedown', handleOutsideClick)
      document.addEventListener('keydown', handleKeyDown)
      setTimeout(() => videoInputRef.current?.focus(), 0)
    }
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [isVideoOpen])

  const pollVideoStatus = async (documentId: string, runId: number, attempt = 0) => {
    if (!isMountedRef.current || pollRunIdRef.current !== runId) return
    if (attempt >= MAX_VIDEO_POLL_ATTEMPTS) {
      setVideoStatus({
        documentId,
        label: 'Video processing timed out. Please try again.',
        progress: 0,
        state: 'failed'
      })
      return
    }
    try {
      const headers = await getAuthHeaders()
      if (!headers || !isMountedRef.current || pollRunIdRef.current !== runId) return

      const res = await axios.get(apiUrl(`/api/v1/documents/${documentId}/status`), { headers })
      if (!isMountedRef.current || pollRunIdRef.current !== runId) return

      const status = res.data?.status
      const step = res.data?.current_step || 'Indexing video...'
      const progress = typeof res.data?.progress === 'number' ? res.data.progress : 0

      if (status === 'COMPLETED') {
        setVideoStatus({ documentId, label: 'Video ready for Q&A', progress: 100, state: 'completed' })
        if (onUploadSuccess) onUploadSuccess()
        pollTimerRef.current = setTimeout(() => {
          if (isMountedRef.current && pollRunIdRef.current === runId) setVideoStatus(null)
        }, 4000)
        return
      }
      if (status === 'FAILED') {
        setVideoStatus({
          documentId,
          label: typeof res.data?.error === 'string' ? res.data.error : 'Video indexing failed',
          progress: 0,
          state: 'failed'
        })
        return
      }

      setVideoStatus({ documentId, label: step, progress, state: 'running' })
      pollTimerRef.current = setTimeout(() => pollVideoStatus(documentId, runId, attempt + 1), 2000)
    } catch (pollErr: any) {
      if (!isMountedRef.current || pollRunIdRef.current !== runId) return
      const httpStatus = pollErr?.response?.status
      if (httpStatus === 401 || httpStatus === 403 || httpStatus === 404) {
        setVideoStatus({ documentId, label: 'Could not check video status', progress: 0, state: 'failed' })
        return
      }
      pollTimerRef.current = setTimeout(() => pollVideoStatus(documentId, runId, attempt + 1), 3000)
    }
  }

  const handleAddVideo = async () => {
    const trimmed = videoUrl.trim()
    if (!trimmed || isSubmittingVideo) return
    if (!isLikelyYouTubeUrl(trimmed)) {
      setVideoPopoverError('Please enter a valid public YouTube link (youtube.com or youtu.be).')
      return
    }
    setIsSubmittingVideo(true)
    setVideoPopoverError(null)
    setError(null)
    pollRunIdRef.current += 1
    const runId = pollRunIdRef.current
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }

    try {
      const headers = await getAuthHeaders()
      if (!headers) throw new Error('No active session')

      const res = await axios.post(
        apiUrl(`/api/v1/chats/${chatId}/videos`),
        {
          url: trimmed,
          include_visuals: includeVisuals,
          preferred_language: preferredLanguage || 'en',
        },
        { headers }
      )

      if (!isMountedRef.current || pollRunIdRef.current !== runId) return
      const docId = res.data?.document_id
      setVideoUrl('')
      setVideoPopoverError(null)
      setIncludeVisuals(false)
      setIsVideoOpen(false)
      if (docId) {
        setVideoStatus({
          documentId: docId,
          label: includeVisuals ? 'Analyzing slides & visuals...' : 'Adding YouTube video...',
          progress: 5,
          state: 'running'
        })
        pollVideoStatus(docId, runId, 0)
      }
    } catch (err: unknown) {
      if (!isMountedRef.current || pollRunIdRef.current !== runId) return
      setVideoPopoverError(extractApiErrorMessage(err, 'Could not add YouTube video'))
    } finally {
      setIsSubmittingVideo(false)
    }
  }

  const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return

    setIsUploading(true)
    setError(null)
    setUploadProgress(0)

    try {
      const headers = await getAuthHeaders({ 'Content-Type': 'multipart/form-data' })
      if (!headers) throw new Error('No active session')

      const formData = new FormData()
      formData.append('file', file)

      const res = await axios.post(
        apiUrl(`/api/v1/chats/${chatId}/documents/`),
        formData,
        {
          headers,
          onUploadProgress: (progressEvent) => {
            if (progressEvent.total) {
              const percentCompleted = Math.round((progressEvent.loaded * 100) / progressEvent.total)
              setUploadProgress(percentCompleted)
            }
          }
        }
      )

      const previewUrl = file.type && file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined
      setUploadedFiles(prev => [...prev, { name: file.name, id: res.data.document_id, size: file.size, type: file.type, previewUrl }])
      if (onUploadSuccess) onUploadSuccess()
      
      setTimeout(() => {
        setIsUploading(false)
        setUploadProgress(0)
      }, 500)
    } catch (err: unknown) {
      console.error(err)
      setError(extractApiErrorMessage(err, 'Upload failed'))
      setIsUploading(false)
    }
    
    // reset input
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  useEffect(() => {
    if (initialModel) {
      setSelectedModel(initialModel)
    }
  }, [initialModel])

  const handleModelChange = (newModel: string) => {
    setSelectedModel(newModel)
    if (onModelChange) onModelChange(newModel)
  }

  const handleSend = (textToSend?: string) => {
    const effectiveText = (textToSend || query).trim()
    if (!effectiveText && uploadedFiles.length === 0) return  // Don't send empty
    if (disabled || isUploading) return

    if (onSendMessage) {
      const attachmentsToSend = uploadedFiles.length > 0 ? [...uploadedFiles] : undefined
      onSendMessage(
        effectiveText || `Analyze uploaded documents`,
        uploadedFiles.map(f => f.id).filter((id): id is string => Boolean(id)),
        selectedModel,
        attachmentsToSend
      )
    }
    setQuery('')
    setUploadedFiles([]) // Clear attachments after sending
  }

  const removeAttachment = (indexToRemove: number) => {
    setUploadedFiles(prev => {
      const target = prev[indexToRemove]
      if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((_, idx) => idx !== indexToRemove)
    })
  }

  return (
    <div className="w-full max-w-4xl mx-auto px-4 space-y-3 z-20 relative">
      
      {/* Suggestions Row ("You can also ask") */}
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-slate-300 select-none">
          <span className="text-[#6366f1] dark:text-indigo-400 text-sm">✦</span>
          <span>You can also ask</span>
        </div>
        
        <div className="flex items-center gap-2 overflow-x-auto pb-1 hide-scrollbar">
          {CHAT_SUGGESTIONS.map((sug, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => handleSend(sug.prompt)}
              disabled={disabled || isUploading}
              className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-white/90 dark:bg-slate-900/90 hover:bg-white dark:hover:bg-slate-800 border border-slate-200/80 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-2xs hover:shadow-xs transition-all active:scale-[0.98] shrink-0 cursor-pointer disabled:opacity-50"
            >
              {sug.icon}
              <span>{sug.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Error alert */}
      {error && (
        <div className="p-2.5 text-xs text-red-700 dark:text-red-300 bg-red-50 dark:bg-red-950/60 border border-red-200 dark:border-red-900/40 rounded-xl flex items-center justify-between">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="text-red-500 hover:text-red-800 dark:hover:text-red-200 font-bold ml-2">✕</button>
        </div>
      )}
      
      {/* Uploading indicator */}
      {isUploading && (
        <div className="flex items-center space-x-2.5 px-3 py-1.5 bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-800 rounded-full w-fit shadow-2xs">
          <div className="w-3.5 h-3.5 border-2 border-emerald-600 border-t-transparent rounded-full animate-spin" />
          <span className="text-xs font-semibold text-emerald-800 dark:text-emerald-300">Uploading document... {uploadProgress}%</span>
        </div>
      )}

      {/* Video Indexing Status Pill */}
      {videoStatus && (
        <div className={`w-full max-w-sm rounded-2xl px-3.5 py-2 text-xs border shadow-2xs transition-all ${
          videoStatus.state === 'failed'
            ? 'bg-red-50/90 dark:bg-red-950/60 border-red-200 dark:border-red-900/50 text-red-700 dark:text-red-300'
            : videoStatus.state === 'completed'
            ? 'bg-emerald-50/90 dark:bg-emerald-950/60 border-emerald-200 dark:border-emerald-800 text-emerald-800 dark:text-emerald-300'
            : 'bg-white/95 dark:bg-slate-900/95 border-slate-200 dark:border-slate-700/80 text-slate-700 dark:text-slate-200'
        }`}>
          <div className="flex items-center justify-between gap-2.5">
            <div className="flex items-center gap-2 min-w-0">
              {videoStatus.state === 'running' ? (
                <div className="w-3.5 h-3.5 border-2 border-[#059669] border-t-transparent rounded-full animate-spin shrink-0" />
              ) : videoStatus.state === 'completed' ? (
                <svg className="w-3.5 h-3.5 text-[#059669] dark:text-emerald-400 shrink-0" fill="none" stroke="currentColor" strokeWidth="2.5" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
                </svg>
              ) : (
                <svg className="w-3.5 h-3.5 text-red-500 shrink-0" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v3.75m9-.75a9 9 0 11-18 0 9 9 0 0118 0zm-9 3.75h.008v.008H12v-.008z" />
                </svg>
              )}
              <span className="font-medium truncate">{videoStatus.label}</span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {videoStatus.state === 'running' && videoStatus.progress > 0 && (
                <span className="text-[11px] font-semibold tabular-nums text-slate-500 dark:text-slate-400">
                  {videoStatus.progress}%
                </span>
              )}
              {videoStatus.state !== 'running' && (
                <button
                  type="button"
                  onClick={() => setVideoStatus(null)}
                  className="opacity-70 hover:opacity-100 cursor-pointer"
                  title="Dismiss"
                >
                  ✕
                </button>
              )}
            </div>
          </div>
          {videoStatus.state === 'running' && (
            <div className="mt-1.5 h-1 w-full rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
              <div
                className="h-full rounded-full bg-[#059669] transition-all duration-300"
                style={{ width: `${Math.max(8, Math.min(100, videoStatus.progress))}%` }}
              />
            </div>
          )}
        </div>
      )}

      {/* Uploaded File Previews */}
      {uploadedFiles.length > 0 && (
        <div className="flex flex-wrap gap-2 px-1">
          {uploadedFiles.map((f, idx) => (
            <div 
              key={idx} 
              className="flex items-center gap-2 bg-emerald-50 dark:bg-emerald-950/70 text-emerald-900 dark:text-emerald-200 border border-emerald-200/80 dark:border-emerald-800/60 px-3 py-1.5 rounded-xl text-xs font-semibold shadow-2xs"
            >
              <svg className="w-3.5 h-3.5 text-[#059669] dark:text-emerald-400" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m0 12.75h7.5m-7.5 3H12M10.5 2.25H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
              </svg>
              <span className="max-w-[180px] truncate">{f.name}</span>
              {f.size && <span className="text-[10px] text-emerald-600 dark:text-emerald-400 font-normal">({Math.round(f.size / 1024)} KB)</span>}
              <button 
                onClick={() => removeAttachment(idx)}
                className="w-4 h-4 flex items-center justify-center rounded-full hover:bg-emerald-200/60 dark:hover:bg-emerald-800/60 text-emerald-700 dark:text-emerald-300 transition-colors cursor-pointer"
                title="Remove attachment"
              >
                ✕
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Floating White Pill Input Container */}
      <div className="relative flex items-center bg-white dark:bg-slate-900 rounded-full p-1.5 sm:p-2 pl-2.5 sm:pl-3.5 shadow-lg shadow-slate-200/60 dark:shadow-black/40 border border-slate-200/90 dark:border-slate-800 focus-within:border-emerald-500 dark:focus-within:border-emerald-500 focus-within:ring-2 focus-within:ring-emerald-500/20 transition-all gap-1 sm:gap-2">
        {/* Hidden File Input */}
        <input 
          type="file" 
          ref={fileInputRef} 
          onChange={handleFileUpload} 
          className="hidden" 
          accept=".pdf,.txt,.md,.docx,.png,.jpg,.jpeg,.webp"
        />
        
        {/* Attachment Paperclip Button */}
        <button 
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={isUploading}
          className="shrink-0 w-7 h-7 sm:w-8 sm:h-8 flex items-center justify-center rounded-full text-slate-400 dark:text-slate-500 hover:text-slate-700 dark:hover:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors disabled:opacity-50 cursor-pointer active:scale-95"
          title="Attach Document"
        >
          <svg className="w-4 h-4 sm:w-5 sm:h-5 -rotate-45" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" d="M18.375 12.739l-7.693 7.693a4.5 4.5 0 01-6.364-6.364l10.94-10.94A3 3 0 1119.5 7.373L8.557 18.315a1.5 1.5 0 11-2.121-2.121l9.818-9.818" />
          </svg>
        </button>

        {/* YouTube Video Link Button + Popover */}
        <div className="relative shrink-0" ref={videoPopoverRef}>
          <button
            type="button"
            onClick={() => {
              setVideoPopoverError(null)
              setIsVideoOpen(prev => !prev)
            }}
            disabled={isSubmittingVideo}
            className={`w-7 h-7 sm:w-8 sm:h-8 flex items-center justify-center rounded-full transition-colors disabled:opacity-50 cursor-pointer active:scale-95 ${
              isVideoOpen
                ? 'text-red-600 dark:text-red-400 bg-red-50 dark:bg-red-950/60'
                : 'text-slate-400 dark:text-slate-500 hover:text-red-600 dark:hover:text-red-400 hover:bg-slate-100 dark:hover:bg-slate-800'
            }`}
            title="Add YouTube Video"
          >
            <svg className="w-4 h-4 sm:w-5 sm:h-5" fill="none" stroke="currentColor" strokeWidth="1.9" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M15.75 10.5l4.72-4.72a.75.75 0 011.28.53v11.38a.75.75 0 01-1.28.53l-4.72-4.72M4.5 18.75h9a2.25 2.25 0 002.25-2.25v-9a2.25 2.25 0 00-2.25-2.25h-9A2.25 2.25 0 002.25 7.5v9a2.25 2.25 0 002.25 2.25z" />
            </svg>
          </button>

          {isVideoOpen && (
            <div className="fixed sm:absolute bottom-20 sm:bottom-full left-3 right-3 sm:left-0 sm:right-auto sm:mb-2.5 sm:w-[340px] p-3.5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700/80 shadow-2xl z-50 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span className="w-5 h-5 rounded-md bg-red-600 text-white flex items-center justify-center shrink-0">
                    <svg className="w-3 h-3 fill-current translate-x-[0.5px]" viewBox="0 0 24 24">
                      <path d="M8 5v14l11-7z" />
                    </svg>
                  </span>
                  <span className="text-xs font-bold text-slate-800 dark:text-slate-100">Add YouTube Video</span>
                </div>
                <button
                  type="button"
                  onClick={() => setIsVideoOpen(false)}
                  className="w-6 h-6 rounded-full flex items-center justify-center text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs cursor-pointer transition-colors"
                >
                  ✕
                </button>
              </div>

              <div className="space-y-1.5">
                <input
                  ref={videoInputRef}
                  type="url"
                  value={videoUrl}
                  onChange={(e) => {
                    setVideoUrl(e.target.value)
                    if (videoPopoverError) setVideoPopoverError(null)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleAddVideo()
                    }
                  }}
                  placeholder="https://youtube.com/watch?v=... or youtu.be/..."
                  className={`w-full px-3 py-2 text-xs rounded-xl bg-slate-50 dark:bg-slate-800 border text-slate-800 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none transition-colors ${
                    videoPopoverError
                      ? 'border-red-400 dark:border-red-500/80 focus:border-red-500'
                      : 'border-slate-200 dark:border-slate-700 focus:border-emerald-500'
                  }`}
                />
                {videoPopoverError && (
                  <p className="text-[11px] text-red-600 dark:text-red-400 leading-snug px-0.5">
                    {videoPopoverError}
                  </p>
                )}
              </div>

              <div className="flex items-center justify-between gap-3 pt-0.5">
                <button
                  type="button"
                  role="switch"
                  aria-checked={includeVisuals}
                  onClick={() => setIncludeVisuals(v => !v)}
                  className="inline-flex items-center gap-2 text-[11px] text-slate-600 dark:text-slate-300 cursor-pointer select-none text-left"
                  title="Automatically reads captions when available; turn on to also read slides & diagrams (max 30 min)"
                >
                  <span
                    className={`relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors ${
                      includeVisuals ? 'bg-[#059669]' : 'bg-slate-300 dark:bg-slate-700'
                    }`}
                  >
                    <span
                      className={`inline-block h-3 w-3 transform rounded-full bg-white shadow transition-transform ${
                        includeVisuals ? 'translate-x-3.5' : 'translate-x-0.5'
                      }`}
                    />
                  </span>
                  <span>Slides &amp; visuals (&le;30m)</span>
                </button>

                <button
                  type="button"
                  onClick={handleAddVideo}
                  disabled={!videoUrl.trim() || isSubmittingVideo}
                  className="px-3.5 py-1.5 rounded-xl bg-[#059669] hover:bg-[#047857] text-white text-xs font-semibold disabled:opacity-40 cursor-pointer transition-colors shrink-0 shadow-2xs"
                >
                  {isSubmittingVideo ? 'Adding...' : 'Add'}
                </button>
              </div>
              {includeVisuals && (
                <p className="text-[10px] text-slate-400 dark:text-slate-500 leading-snug">
                  Reads on-screen slides, diagrams &amp; code (max 30 min).
                </p>
              )}
            </div>
          )}
        </div>

        {/* Text Input */}
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSend()}
          placeholder="Ask anything about your documents..."
          disabled={disabled}
          className="flex-1 min-w-0 bg-transparent px-1.5 sm:px-3 text-xs sm:text-sm text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none disabled:opacity-50 font-sans"
        />

        {/* Right Tools: Model Selector Pill + Send Button */}
        <div className="flex items-center gap-1 sm:gap-2 shrink-0 pr-0.5 sm:pr-1">
          {/* Model Selector Pill */}
          <ModelSelector
            selectedModel={selectedModel}
            onSelectModel={handleModelChange}
            dropDirection="up"
          />

          {/* Send Button */}
          <button
            type="button"
            onClick={() => handleSend()}
            disabled={(!query.trim() && uploadedFiles.length === 0) || disabled || isUploading}
            className="w-8 h-8 sm:w-10 sm:h-10 rounded-full bg-[#059669] hover:bg-[#047857] text-white flex items-center justify-center shadow-md shadow-emerald-600/20 active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer shrink-0"
            title="Send message"
          >
            <svg className="w-3.5 h-3.5 sm:w-4 sm:h-4 fill-current translate-x-0.5" viewBox="0 0 24 24">
              <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  )
}
