import { SignJWT, jwtVerify } from "jose";

function sessionKey() {
  const key = new TextEncoder().encode(process.env.JWT_SECRET);
  if (key.length < 32) throw new Error("JWT_SECRET must contain at least 32 bytes");
  return key;
}

export async function encrypt(user: { username: string; email: string }) {
  return new SignJWT({ username: user.username, email: user.email })
    .setProtectedHeader({ alg: "HS256" }).setIssuedAt().setExpirationTime("1d").sign(sessionKey());
}

export async function decrypt(token: string) {
  const key = sessionKey();
  try {
    const { payload } = await jwtVerify(token, key, { algorithms: ["HS256"] });
    if (typeof payload.username !== "string" || typeof payload.email !== "string") return null;
    return { username: payload.username, email: payload.email };
  } catch {
    return null;
  }
}
