import { DocumentWorkspace } from '../components/DocumentWorkspace'
import { useAppContext } from '../context/AppContext'
import { NotFoundPage } from './NotFoundPage'
export function DocumentPage() {
  const { route } = useAppContext()
  if (route.kind === 'missing') return <NotFoundPage />
  return <DocumentWorkspace />
}
