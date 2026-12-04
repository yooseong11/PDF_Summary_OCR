import { createContext, useContext } from 'react'
import type { useAppController } from '../hooks/useAppController'

export const AppContext = createContext<ReturnType<typeof useAppController> | null>(null)

export function useAppContext() {
  const app = useContext(AppContext)
  if (!app) throw new Error('AppProvider가 필요합니다')
  return app
}
