import type { ReactNode } from 'react'
import { useAppContext } from './AppContext'
import { DocumentsContext } from './DocumentsContext'
import { useDocuments } from '../hooks/useDocuments'
export function DocumentsProvider({ children }: { children: ReactNode }) {
  const { tab, liveJobs, onDeleted } = useAppContext()
  const documents = useDocuments({ active: tab === 'list', liveJobs, onDeleted })
  return <DocumentsContext.Provider value={documents}>{children}</DocumentsContext.Provider>
}
