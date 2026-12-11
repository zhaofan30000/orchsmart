import { logoutAction } from "@/app/data/auth-actions";
import { LogOut } from "lucide-react";

export function LogoutButton() {
  return (
    <form action={logoutAction}>
      <button type="submit" className="flex w-full items-center gap-2 px-2 py-1.5 text-sm text-left">
      <LogOut className="w-6 h-6 hover:text-primary" /> Logout
      </button>
    </form>
  );
}