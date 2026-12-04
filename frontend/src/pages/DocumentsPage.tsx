import { DocumentList } from '../components/DocumentList'
import { useDocumentsContext } from '../context/DocumentsContext'
import { useAppContext } from '../context/AppContext'

export function DocumentsPage() {
  const { listQ, listMode, listRows, listPage, listTotal, listLoading, listError, listNote, deletingKey, listPages, searchList, removeListRow } = useDocumentsContext()
  const { liveByDoc, liveJobs, openJob, openSaved } = useAppContext()
  return (
        <DocumentList
          rows={listRows} mode={listMode} page={listPage} pages={listPages} total={listTotal}
          loading={listLoading} error={listError} note={listNote}
          deletingKey={deletingKey} onRemove={removeListRow} jobsByDoc={liveByDoc}
          activeJobs={liveJobs} onOpenJob={openJob}
          onOpen={openSaved} onPage={(p) => searchList(listMode, listQ, p)}
        />
  )
}
