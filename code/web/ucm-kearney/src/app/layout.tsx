import type { Metadata } from "next";
import "./globals.css";
import { HeaderTitleProvider } from "@/lib/header-title-context";





export const metadata: Metadata = {
  title: "UCM-Kearney Irrigation",
  description: "OrchSmart irrigation dashboard",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body
        className="antialiased"
      >
        <HeaderTitleProvider>
        {children}
        </HeaderTitleProvider>
        
      </body>
    </html>
  );
}
