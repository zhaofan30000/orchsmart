import { getUserMeLoader } from "@/lib/get-user-me-loader"

export async function GET() {
    try {
        const res = await getUserMeLoader()
        if (!res.ok) {
            return new Response(JSON.stringify({ error: "Unauthorized" }), {
              status: 401,
              headers: { "Content-Type": "application/json" },
            })
          }
          return new Response(JSON.stringify({ res }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
    } catch (error) {
        console.error("Error in /api/me:", error)
    
        return new Response(JSON.stringify({ error: "Internal Server Error" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        })
      }
    
}
