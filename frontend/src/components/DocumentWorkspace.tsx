import { AskPanel } from './AskPanel'
import { KeywordView } from './KeywordView'
import { PdfPreview } from './PdfPreview'
import { ErrorState, Processing } from './Processing'
import { SimilarDocuments } from './SimilarDocuments'
import { Splitter } from './Splitter'
import { SummaryView } from './SummaryView'
import { blockId } from '../lib/blocks'
import { usePreviewLayout } from '../hooks/usePreviewLayout'
import { useAppContext } from '../context/AppContext'

export function DocumentWorkspace() {
  const {
     extractKind, summaryProgress,  blockNavigation, 
       converted, 
     followedWaiting, goHome, hoveredBlock, job, jobNote,
    linkedDoc,   previewFile, previewRequest, queueNote,
    result, resultTab, run, savedLoading, setBlockNavigation, setHoveredBlock,
    setPreview, setResultTab, showWorkspace,  summaryDraft, summaryMode,
    sourceBlock, setSourceBlock, previewPageRequest, setPreviewPageRequest,
  } = useAppContext()
  const { previewMin, autoPreviewW, changePreviewW, maxPreviewW, shownPreviewW, workspace } = usePreviewLayout(showWorkspace)
  return <>
          {showWorkspace && (
          <div className="workspace" ref={workspace} style={{ gridTemplateColumns: `${shownPreviewW}px 16px minmax(0, 1fr)` }}>
            <aside className="card preview-card">
              <PdfPreview key={previewFile ? `${previewFile.name}:${previewFile.size}:${previewFile.lastModified}` : 'none'}
                request={previewRequest} file={previewFile} onInfo={converted ? undefined : setPreview}
                // 결과가 화면에 있을 때만 블록을 원문과 잇는다 (다시 요약하는 중에는 눌러도 갈 곳이 없음)
                onBlockHover={linkedDoc ? (block) => setHoveredBlock(block ? blockId(linkedDoc.document_id, block) : null) : undefined}
                onBlockClick={linkedDoc ? (block) => {
                  setBlockNavigation({ id: blockId(linkedDoc.document_id, block) })
                  setResultTab('keywords')
                } : undefined}
                highlightBlock={sourceBlock} pageRequest={previewPageRequest}
                overlayPages={result && previewFile && (previewFile.name === result.file_name || previewFile === converted) ? result.pages : null} />
            </aside>
            <Splitter width={shownPreviewW} min={previewMin} max={maxPreviewW} defaultWidth={autoPreviewW} onChange={changePreviewW} />
            <main className="card result-card">
              {savedLoading && <div className="placeholder" role="status">문서 불러오는 중…</div>}
              {job.stage === 'idle' && !result && (
                <div className="placeholder">
                  {job.docId !== undefined ? '아직 요약하지 않은 문서입니다. 시작하기를 누르세요.'
                    : '파일을 선택하고 시작하기를 누르면 여기에 결과가 나옵니다.'}
                </div>
              )}
              {(job.stage === 'uploading' || job.stage === 'extracting' || job.stage === 'summarizing') && (
                <Processing stage={job.stage} uploadPct={job.uploadPct} extractKind={extractKind} startedAt={job.startedAt}
                  progress={summaryProgress ?? job.progress} draft={summaryDraft} summaryMode={summaryMode}
                  jobNote={followedWaiting ? '' : jobNote} waitingNote={followedWaiting ? queueNote : undefined} />
              )}
              {job.stage === 'error' && <ErrorState error={job.error} onRetry={() => run(job.docId !== undefined)} />}
              {job.stage === 'done' && result && (
                <>
                  <div className="result-tabs">
                    <button className={resultTab === 'summary' ? 'active' : ''} onClick={() => setResultTab('summary')}>요약</button>
                    <button className={resultTab === 'keywords' ? 'active' : ''} onClick={() => setResultTab('keywords')}>원문</button>
                    <button className={resultTab === 'similar' ? 'active' : ''} onClick={() => setResultTab('similar')}>비슷한 문서</button>
                    <button className={resultTab === 'ask' ? 'active' : ''} onClick={() => setResultTab('ask')}>질문하기</button>
                  </div>
                  {resultTab === 'summary' && <SummaryView doc={result} onNew={goHome} />}
                  {resultTab === 'keywords' && <KeywordView doc={result} activeBlock={hoveredBlock}
                    onSourceHover={setSourceBlock}
                    onSourceSelect={(page) => setPreviewPageRequest((r) => ({ page, seq: (r?.seq ?? 0) + 1 }))} blockNavigation={blockNavigation} onNavigated={() => setBlockNavigation(null)} />}
                  {/* 탭을 한 번 연 뒤에는 결과를 유지하려고 계속 마운트해 둔다 (처음 열 때 한 번만 찾는다) */}
                  <SimilarDocuments key={result.document_id} doc={result} active={resultTab === 'similar'} />
                  <AskPanel key={`ask-${result.document_id}`} doc={result} active={resultTab === 'ask'} />
                </>
              )}
            </main>
          </div>)}
  </>
}
