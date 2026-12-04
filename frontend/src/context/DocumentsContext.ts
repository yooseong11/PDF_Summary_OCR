import { createContext, useContext } from 'react'
import type { useDocuments } from '../hooks/useDocuments'
export const DocumentsContext = createContext<ReturnType<typeof useDocuments> | null>(null)
export function useDocumentsContext() {
  const value = useContext(DocumentsContext)
  if (!value) throw new Error('DocumentsProvider가 필요합니다')
  return value
}
