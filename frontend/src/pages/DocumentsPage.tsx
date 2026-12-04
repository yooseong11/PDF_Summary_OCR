import { DocumentList } from '../components/DocumentList'
import { useAppContext } from '../context/AppContext'

export function DocumentsPage() {
  const {
    deletingKey, listError, listLoading, listMode, listNote, listPage,
    listPages, listQ, listRows, listTotal, liveByDoc, liveJobs,
    openJob, openSaved, reindexListRow, reindexingId, removeListRow, searchList,
  } = useAppContext()
  return (
        <DocumentList
          rows={listRows} mode={listMode} page={listPage} pages={listPages} total={listTotal}
          loading={listLoading} error={listError} note={listNote}
          deletingKey={deletingKey} onRemove={removeListRow} jobsByDoc={liveByDoc}
          activeJobs={liveJobs} onOpenJob={openJob}
          reindexingId={reindexingId} onReindex={reindexListRow}
          onOpen={openSaved} onPage={(p) => searchList(listMode, listQ, p)}
        />
  )
}
