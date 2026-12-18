import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react'

export type ToastTone = 'success' | 'error' | 'info'

interface ToastItem {
  id: number
  tone: ToastTone
  message: string
}

interface ToastApi {
  show: (message: string, tone?: ToastTone) => void
  success: (message: string) => void
  error: (message: string) => void
  info: (message: string) => void
}

const ToastContext = createContext<ToastApi | null>(null)

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const idRef = useRef(1)

  const dismiss = useCallback((id: number) => {
    setItems((prev) => prev.filter((item) => item.id !== id))
  }, [])

  const show = useCallback(
    (message: string, tone: ToastTone = 'info') => {
      const clean = message.trim()
      if (!clean) return
      const id = idRef.current++
      setItems((prev) => [...prev.slice(-3), { id, tone, message: clean }])
      window.setTimeout(() => {
        dismiss(id)
      }, tone === 'error' ? 5500 : 3800)
    },
    [dismiss],
  )

  const api = useMemo<ToastApi>(
    () => ({
      show,
      success: (msg) => show(msg, 'success'),
      error: (msg) => show(msg, 'error'),
      info: (msg) => show(msg, 'info'),
    }),
    [show],
  )

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[calc(100vw-2rem)] max-w-sm flex-col gap-2 sm:bottom-5 sm:right-5"
      >
        {items.map((item) => {
          const style =
            item.tone === 'success'
              ? {
                  box: 'border-emerald-200/90 bg-white text-stone-900',
                  iconCls: 'text-emerald-600 bg-emerald-50',
                  Icon: CheckCircle2,
                }
              : item.tone === 'error'
                ? {
                    box: 'border-rose-200/90 bg-white text-stone-900',
                    iconCls: 'text-rose-600 bg-rose-50',
                    Icon: AlertCircle,
                  }
                : {
                    box: 'border-[#E7E1D8] bg-white text-stone-900',
                    iconCls: 'text-amber-700 bg-amber-50',
                    Icon: Info,
                  }
          const Icon = style.Icon
          return (
            <div
              key={item.id}
              role="status"
              className={`pointer-events-auto animate-toast-in flex items-start gap-2.5 rounded-2xl border px-3.5 py-3 shadow-[0_10px_30px_rgba(28,25,23,0.10)] ${style.box}`}
            >
              <span className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-lg ${style.iconCls}`}>
                <Icon className="h-3.5 w-3.5" />
              </span>
              <p className="flex-1 text-xs font-medium leading-relaxed text-stone-800">{item.message}</p>
              <button
                type="button"
                onClick={() => dismiss(item.id)}
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition-colors"
                aria-label="關閉通知"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext)
  if (!ctx) {
    throw new Error('useToast must be used within ToastProvider')
  }
  return ctx
}
