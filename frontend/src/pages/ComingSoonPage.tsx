import { Sparkles } from 'lucide-react'

interface ComingSoonProps {
  title: string
  phase: string
  description: string
  bullets: string[]
}

export function ComingSoonPage({ title, phase, description, bullets }: ComingSoonProps) {
  return (
    <div className="max-w-2xl mx-auto py-10">
      <div className="rounded-3xl border border-stone-200 bg-white p-8 shadow-sm">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-900">
          <Sparkles className="h-3.5 w-3.5" /> {phase}
        </span>
        <h1 className="mt-4 text-2xl font-bold text-stone-900">{title}</h1>
        <p className="mt-2 text-sm text-stone-500 leading-relaxed">{description}</p>
        <ul className="mt-5 space-y-2.5 text-sm text-stone-700">
          {bullets.map((b) => (
            <li key={b} className="flex items-start gap-2">
              <span className="mt-1.5 h-2 w-2 rounded-full bg-amber-500 shrink-0" />
              <span>{b}</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
