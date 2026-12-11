"use client"

import { useEffect } from "react"
import { useHeaderTitle } from "@/lib/header-title-context"

export function SetHeaderTitle({ title }: { title: string }) {
  const { setTitle } = useHeaderTitle()

  useEffect(() => {
    setTitle(title)
  }, [title, setTitle])

  return null
}
