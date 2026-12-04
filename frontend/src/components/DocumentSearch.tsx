import { SearchIsland } from './SearchIsland'
import { useDocumentsContext } from '../context/DocumentsContext'
export function DocumentSearch() {
  const { listQ, listLoading, setListQ, searchList } = useDocumentsContext()
  return <SearchIsland q={listQ} loading={listLoading} onQ={setListQ} onSubmit={() => searchList(listQ, 1)} />
}
