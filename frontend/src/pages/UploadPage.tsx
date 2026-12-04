import { UploadCard } from '../components/UploadCard'
import { DocumentWorkspace } from '../components/DocumentWorkspace'
import { useAppContext } from '../context/AppContext'
export function UploadPage() {
  const { file, shownFileError, allowed, maxMb, busy, canSubmit, blockedReason, chooseFile, openSaved, showWorkspace, summaryMode, chooseSummaryMode, run, docId, job } = useAppContext()
  return <>
          <UploadCard {...{
              file, fileError: shownFileError, accept: allowed, maxMb,
              busy, canSubmit, submitBlockedReason: blockedReason,
              onFile: chooseFile, onOpenSaved: openSaved, compact: showWorkspace,
              summaryMode, onSummaryMode: chooseSummaryMode,
              onSubmit: () => run(docId !== undefined && (job.stage === 'idle' || job.stage === 'error' || job.stage === 'done')),
          }} />
    <DocumentWorkspace />
  </>
}
