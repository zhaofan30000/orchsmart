import { cookies } from "next/headers";
import { decrypt } from "./session";

async function getAuthToken() {
  const cookieStore = await cookies();
  const authToken = cookieStore.get("jwt")?.value;
  return authToken;
}

export async function getUserMeLoader() {

  const authToken = await getAuthToken();
  if (!authToken) return { ok: false, data: null, error: null };
    const payload = await decrypt(authToken);
    if (!payload) return { ok: false, data: null, error: null };
    return { ok: true, data: payload, error: null };

}
