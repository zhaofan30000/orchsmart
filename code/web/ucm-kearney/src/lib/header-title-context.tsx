"use client"

import { createContext, useContext, useState } from "react"

type HeaderTitleContextType = {
  title: string
  setTitle: (title: string) => void
}

const HeaderTitleContext = createContext<HeaderTitleContextType | undefined>(undefined)

export function HeaderTitleProvider({ children }: { children: React.ReactNode }) {
  const [title, setTitle] = useState("Irrigation Schedules")
  return (
    <HeaderTitleContext.Provider value={{ title, setTitle }}>
      {children}
    </HeaderTitleContext.Provider>
  )
}

export function useHeaderTitle() {
  const context = useContext(HeaderTitleContext)
  if (!context) {
    throw new Error("useHeaderTitle must be used within a HeaderTitleProvider")
  }
  return context
}
