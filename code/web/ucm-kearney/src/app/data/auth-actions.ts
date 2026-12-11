"use server";

import { loginUser, registerUser } from "@/lib/couchdb";
import { hashPassword } from "@/lib/crypto";
import { z } from "zod";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

const config = {
    maxAge: 60 * 60 * 24 * 7,
    path: "/",
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const
  };

const schemaRegister = z.object({
    username: z.string().min(3).max(20, {
      message: "Username must be between 3 and 20 characters",
    }),
    password: z.string().min(6).max(100, {
      message: "Password must be between 6 and 100 characters",
    }),
    email: z.string().email({
      message: "Please enter a valid email address",
    }),
  });

export async function registerUserAction(prevState: any, formData: FormData) {
  
  if (process.env.ORCHSMART_ALLOW_SIGNUP !== "true") return { ...prevState, message: "Registration is closed.", backendErrors: { message: "Registration is closed." }, zodErrors: null };
  const validatedFields = schemaRegister.safeParse({
    username: formData.get("username"),
    password: formData.get("password"),
    email: formData.get("email"),
  });

  if (!validatedFields.success) {
    return {
      ...prevState,
      zodErrors: validatedFields.error.flatten().fieldErrors,
      backendErrors: null,
      message: "Missing Fields. Failed to Register.",
    };
  }

    validatedFields.data.password = await hashPassword(validatedFields.data.password);
    validatedFields.data.username = validatedFields.data.username.toLowerCase();
    const responseData = await registerUser(validatedFields.data);

  if (!responseData) {
    return {
      ...prevState,
      backendErrors: null,
      zodErrors: null,
      message: "Ops! Something went wrong. Please try again.",
    };
  }

  if (responseData.error) {
    return {
      ...prevState,
      backendErrors: responseData.error,
      zodErrors: null,
      message: "Failed to Register.",
    };
  }

  const cookieStore = await cookies();
  cookieStore.set("jwt", responseData.jwt, config);
  redirect("/dashboard");
}

const schemaLogin = z.object({
    username: z
      .string()
      .min(3, {
        message: "Username must have at least 3 or more characters",
      })
      .max(20, {
        message: "Please enter a valid username or email address",
      }),
    password: z
      .string()
      .min(6, {
        message: "Password must have at least 6 or more characters",
      })
      .max(100, {
        message: "Password must be between 6 and 100 characters",
      }),
  });

export async function loginUserAction(prevState: any, formData: FormData) {
    const validatedFields = schemaLogin.safeParse({
      username: formData.get("username"),
      password: formData.get("password"),
    });
    if (!validatedFields.success) {
      return {
        ...prevState,
        zodErrors: validatedFields.error.flatten().fieldErrors,
        message: "Missing Fields. Failed to Login.",
      };
    }
  
    const responseData = await loginUser({ ...validatedFields.data, username: validatedFields.data.username.toLowerCase() });
  
    if (!responseData) {
      return {
        ...prevState,
        backendErrors: null,
        zodErrors: null,
        message: "Ops! Something went wrong. Please try again.",
      };
    }
  
    if (responseData.error) {
      return {
        ...prevState,
        backendErrors: responseData.error,
        zodErrors: null,
        message: "Failed to Login.",
      };
    }
  
  
    const cookieStore = await cookies();
    cookieStore.set("jwt", responseData.jwt, config);
  
    redirect("/dashboard");
  }
  
  export async function logoutAction() {
    const cookieStore = await cookies();
    cookieStore.set("jwt", "", { ...config, maxAge: 0 });
    redirect("/dashboard");
  }