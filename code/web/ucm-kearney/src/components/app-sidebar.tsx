"use client"

import * as React from "react"
import { useEffect, useState } from "react"

import {
  ArrowUpCircleIcon,
  BarChartIcon,
  CameraIcon,
  ClipboardListIcon,
  DatabaseIcon,
  FileCodeIcon,
  FileIcon,
  FileTextIcon,
  FolderIcon,
  HelpCircleIcon,
  LayoutDashboardIcon,
  ListIcon,
  SearchIcon,
  SettingsIcon,
  UsersIcon,
  CirclePlusIcon,
  CircleDotIcon,
  PlusCircleIcon
} from "lucide-react"

import { NavDocuments } from "@/components/nav-documents"
import { NavMain } from "@/components/nav-main"
import { NavSecondary } from "@/components/nav-secondary"
import { NavUser } from "@/components/nav-user"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar"

const data = {
  navMain: [
    {
      title: "Dashboard",
      url: "/dashboard",
      icon: LayoutDashboardIcon,
    },

    {
      title: "Add a new Schedule",
      url: "/dashboard/add-irrigation-schedule",
      icon: PlusCircleIcon,
    },

    {
      title: "Upcoming Irrigations",
      url: "/dashboard/upcoming-irrigation-schedules",
      icon: ListIcon,
    },

    {
      title: "Past Irrigations",
      url: "/dashboard/past-irrigations",
      icon: ListIcon,
    },
    
    {
      title: "Moisture Reports",
      url: "/dashboard/reports",
      icon: BarChartIcon,
    },
    {
      title: "ET Irrigation Calendar",
      url: "/dashboard/irrigation-settings",
      icon: SettingsIcon,
    },
    {
      title: "AI Irrigation Settings",
      url: "/dashboard/ai-irrigation-settings",
      icon: SettingsIcon,
    },
    {
      title: "Valve Controller",
      url: "/dashboard/valve-controller",
      icon: CircleDotIcon,
    },
    {
      title: "Data Export",
      url: "/dashboard/data-export",
      icon: DatabaseIcon,
    }
  ],
  navClouds: [
    {
      title: "Capture",
      icon: CameraIcon,
      isActive: true,
      url: "#",
      items: [
        {
          title: "Active Proposals",
          url: "#",
        },
        {
          title: "Archived",
          url: "#",
        },
      ],
    },
    {
      title: "Proposal",
      icon: FileTextIcon,
      url: "#",
      items: [
        {
          title: "Active Proposals",
          url: "#",
        },
        {
          title: "Archived",
          url: "#",
        },
      ],
    },
    {
      title: "Prompts",
      icon: FileCodeIcon,
      url: "#",
      items: [
        {
          title: "Active Proposals",
          url: "#",
        },
        {
          title: "Archived",
          url: "#",
        },
      ],
    },
  ],
  navSecondary: [
    {
      title: "Get Help",
      url: "#",
      icon: HelpCircleIcon,
    },
    {
      title: "Search",
      url: "#",
      icon: SearchIcon,
    },
  ],
  documents: [
  ],
}

export function AppSidebar({ ...props }: React.ComponentProps<typeof Sidebar>) {
  const [user, setUser] = useState<any>(null)
  useEffect(() => {
    const loadUser = async () => {
      try {
        const res = await fetch("/api/me", { cache: "no-store" })
        const result = await res.json()
  
        if (result?.res?.ok) {
          setUser(result.res.data)
        } else {
          console.warn("Not authenticated")
        }
      } catch (err) {
        console.error("Error fetching user:", err)
      }
    }
  
    loadUser()
  }, [])
  
  return (
    <Sidebar collapsible="offcanvas" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton
              asChild
              className="data-[slot=sidebar-menu-button]:!p-1.5"
            >
              <a href="/dashboard">
                <ArrowUpCircleIcon className="h-5 w-5" />
                <span className="text-base font-semibold">UCM-KARE v1.0</span>
              </a>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <NavMain items={data.navMain} />
      </SidebarContent>
      <SidebarFooter>
        {user && <NavUser user={user} />}
      </SidebarFooter>
    </Sidebar>
  )
}
