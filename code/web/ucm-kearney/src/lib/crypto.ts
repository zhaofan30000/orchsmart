import "server-only";
import bcrypt from "bcryptjs";
export { encrypt } from "./session";

export async function hashPassword(password: string) {
    const salt = await bcrypt.genSalt(10);
    const hash = await bcrypt.hash(password, salt);
    return hash;
}

export async function comparePassword(password: string, hashed: string) {
  const res = await bcrypt.compare(password, hashed); 
  return res
}
