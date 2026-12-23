import type React from 'react'

/**
 * Excel-style keyboard navigation for numeric grid tables.
 * Attach `data-grid={gridId}`, `data-r={rowIndex}`, `data-c={colIndex}` to each input.
 * - Enter / ArrowDown: move straight down to the next enabled row (same column)
 * - Shift+Enter / ArrowUp: move straight up to the previous enabled row
 * - ArrowRight / ArrowLeft: move right/left when cursor is at edge or all text is selected
 * - Escape: blur current cell
 */
export function handleExcelGridKeyDown(
  e: React.KeyboardEvent<HTMLInputElement>,
  gridId: string,
  rowIdx: number,
  colIdx: number,
  maxRows: number,
  maxCols: number,
): void {
  const input = e.currentTarget
  let dr = 0
  let dc = 0

  if (e.key === 'Enter') {
    dr = e.shiftKey ? -1 : 1
  } else if (e.key === 'ArrowDown') {
    dr = 1
  } else if (e.key === 'ArrowUp') {
    dr = -1
  } else if (e.key === 'ArrowRight') {
    const valLen = input.value.length
    const start = input.selectionStart ?? valLen
    const end = input.selectionEnd ?? valLen
    const allSelected = valLen > 0 && start === 0 && end === valLen
    if (valLen === 0 || allSelected || (start === valLen && end === valLen)) {
      dc = 1
    } else {
      return
    }
  } else if (e.key === 'ArrowLeft') {
    const valLen = input.value.length
    const start = input.selectionStart ?? 0
    const end = input.selectionEnd ?? 0
    const allSelected = valLen > 0 && start === 0 && end === valLen
    if (valLen === 0 || allSelected || (start === 0 && end === 0)) {
      dc = -1
    } else {
      return
    }
  } else if (e.key === 'Escape') {
    input.blur()
    return
  } else {
    return
  }

  e.preventDefault()

  let r = rowIdx + dr
  let c = colIdx + dc
  let guard = 0
  while (r >= 0 && r < maxRows && c >= 0 && c < maxCols && guard < 120) {
    guard += 1
    const sel = `input[data-grid="${gridId}"][data-r="${r}"][data-c="${c}"]:not(:disabled)`
    const next = document.querySelector<HTMLInputElement>(sel)
    if (next) {
      next.focus()
      next.select()
      next.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      return
    }
    r += dr
    c += dc
  }
}

/**
 * Clean a raw numeric input string (allowing empty, integers, or single decimal point).
 * Returns null if invalid characters were typed.
 */
export function sanitizeGridNumericInput(raw: string): string | null {
  const trimmed = raw.trim()
  if (trimmed === '') return ''
  if (/^\d*(\.\d*)?$/.test(trimmed)) return trimmed
  return null
}

/**
 * Parse clipboard text copied from Excel / Google Sheets (tab-separated cols, newline-separated rows).
 * Returns null when clipboard is just a single plain value (let default input paste handle it).
 */
export function parseExcelClipboardBlock(text: string): string[][] | null {
  if (!text || (!text.includes('\n') && !text.includes('\t'))) {
    return null
  }
  const lines = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
  // Drop trailing empty line commonly added by Excel copy
  while (lines.length > 0 && lines[lines.length - 1] === '') {
    lines.pop()
  }
  if (lines.length === 0) return null
  return lines.map((line) => line.split('\t').map((cell) => cell.trim()))
}
