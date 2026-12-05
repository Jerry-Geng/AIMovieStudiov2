import type { Metadata } from "next";
import "./globals.css";
import "@xyflow/react/dist/style.css";
import { LocaleProvider } from "@/components/LocaleProvider";
import { AuthProvider } from "@/lib/useAuth";
import { WorkspaceFeedbackProvider } from "@/components/shared/WorkspaceFeedback";

export const metadata: Metadata = {
  title: "AI Movie Studio 2",
  description: "Professional AI Filmmaking Workstation",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="zh-CN">
      <body className="bg-studio-bg text-studio-text antialiased">
        <AuthProvider><LocaleProvider><WorkspaceFeedbackProvider>{children}</WorkspaceFeedbackProvider></LocaleProvider></AuthProvider>
      </body>
    </html>
  );
}
