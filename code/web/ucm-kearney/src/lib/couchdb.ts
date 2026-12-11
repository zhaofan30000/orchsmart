import "server-only";
import { comparePassword, encrypt } from "./crypto"



  export type Schedule = {
    _id: string
    title: string
    date: string
    status: string
  }

  function databaseAuth(): string {
    const user = process.env.COUCH_DB_USER;
    const password = process.env.COUCH_DB_PASS;
    if (!user || !password) throw new Error("Missing CouchDB service credentials");
    return Buffer.from(user + ":" + password, "utf8").toString("base64");
  }

  function databaseUrl(): string {
    const value = process.env.COUCH_DB_URL || "http://localhost:5984";
    return value.replace(/\/$/, "");
  }


  function formatToLocal(dateString: string): string {
    const date = new Date(dateString)
    const pad = (n: number) => String(n).padStart(2, "0")
  
    const year = date.getFullYear()
    const month = pad(date.getMonth() + 1)
    const day = pad(date.getDate())
    const hours = pad(date.getHours())
    const minutes = pad(date.getMinutes())
    const seconds = pad(date.getSeconds())
  
    return `${year}-${month}-${day}-${hours}-${minutes}-${seconds}`
  }
  

  export async function addSchedule(schedule: any, user: any): Promise<any> {
    
    const requested_start_time = formatToLocal(schedule.datetime);
    const results = [];
    let payload = {}
    let db_entry_key_suffix = ''
    if (schedule.valve_type == 'AI') {
      payload = {
            "requested_start_time": requested_start_time,
            "valve_type": 'AI',
            "row_no": schedule.row_no,
            "planned_by": user.data.username,
            "duration_mins": schedule.duration,
            "status": "REQUESTED"
        }
      db_entry_key_suffix = `AI-Row-${schedule.row_no}`
    } else {
      payload = {
            "requested_start_time": requested_start_time,
            "valve_type": 'TRAD',
            "planned_by": user.data.username,
            "duration_mins": schedule.duration,
            "status": "REQUESTED"
        }
      db_entry_key_suffix = `TRAD`
    }

    const res = await fetch(`${databaseUrl()}/irrigation_schedules/${requested_start_time}-${db_entry_key_suffix}`, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Basic " + databaseAuth(),
        },
        body: JSON.stringify(payload),
      })

      let doc = {};
      if (res.status === 200) {
        doc = await res.json()
        results.push(doc)
      } else if (res.status === 201) {
        results.push(doc)
      } else if (res.status === 404) {
        results.push(null);
      } else {
        console.error("Unexpected response:", res.status)
        results.push(null);
      }

    
    return res.ok ? results : null;
    
  }

  export async function getScheduleRev(doc_id: string): Promise<string> {
    const res = await fetch(`${databaseUrl()}/irrigation_schedules/${encodeURIComponent(doc_id)}`, {
      method: "GET",
      headers: {
        Authorization: "Basic " + databaseAuth(),
      },
    })
  
    if (!res.ok) {
      throw new Error("Failed to fetch latest revision")
    }
  
    const doc = await res.json()
    if (!["REQUESTED", "SCHEDULED", "NO_IRRIGATION", "MISSED", "SUPERSEDED", "VALVE_CLOSED"].includes(doc.status)) throw new Error("Active irrigation cannot be deleted");
    return doc._rev
  }

  export async function deleteScheduleWithFreshRev(doc_id: string, displayedRevision: string) {
    const latestRev = await getScheduleRev(doc_id)
    if (latestRev !== displayedRevision) throw new Error("Schedule changed; refresh before deleting")
    const res = await fetch(`${databaseUrl()}/irrigation_schedules/${encodeURIComponent(doc_id)}?rev=${latestRev}`, {
      method: "DELETE",
      headers: {
        Authorization: "Basic " + databaseAuth(),
      },
    })
  
    if (!res.ok) {
      const errorText = await res.text()
      throw new Error(`Failed to delete: ${res.statusText} – ${errorText}`)
    }
  
    return await res.json()
  }
  

  
  
  
  
  export async function getSchedules(statusFilters=['REQUESTED', 'SCHEDULED']): Promise<any[]> {
    const res = await fetch(`${databaseUrl()}/irrigation_schedules/_find`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Basic " + databaseAuth(),
      },
      body: JSON.stringify({
        fields: ["_id", "_rev", "requested_start_time", "duration_mins", "valve_type", "row_no", "planned_by", "status", "actual_start_time", "actual_stop_time"],
        selector: {
          status: { $in: statusFilters },
        },
        'limit': 50000,
        'sort': [{'requested_start_time': 'asc'}]
      }),
    });
  
    if (!res.ok) {
        return [];
    }
  
    const data = await res.json();
    return data.docs;

  }

  export async function updateWeekSettings(data: any): Promise<any> {
    const res = await fetch(`${databaseUrl()}/weekly_irr_settings/${encodeURIComponent(data.start_date)}`, {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Basic " + databaseAuth(),
      },
      body: JSON.stringify(data),
    })
    let doc = {};
    if (res.status === 200) {
       doc = await res.json()
      return doc;
    } else if (res.status === 201) {
      return doc;
    } else if (res.status === 404) {
      return null;
    } else {
      console.error("Unexpected response:", res.status)
      return null;
    }
  }

  export async function getUpcomingWeeklyIrrSettings(search_date: string): Promise<any[]> {

    const res = await fetch(`${databaseUrl()}/weekly_irr_settings/_find`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Basic " + databaseAuth(),
      },
      body: JSON.stringify({
          "selector": {
            "end_date": {
              "$gte": search_date
            }
          },
          "sort": [{ "end_date": "asc" }]
      }),
    });
  
    if (!res.ok) {
        return [];
    }
  
    const data = await res.json();
    return data.docs;

  }

  export async function getWeekSettings(start_date: string): Promise<any> {
    const res = await fetch(`${databaseUrl()}/weekly_irr_settings/${encodeURIComponent(start_date)}`, {
      method: "GET",
      headers: {
        Authorization: "Basic " + databaseAuth(),
      },
    })
    let doc = {};
    if (res.status === 200) {
       doc = await res.json()

      return doc;
    } else if (res.status === 404) {
      return null;
    } else {
      console.error("Unexpected response:", res.status)
      return null;
    }
  }

  export type User = {
    username: string
    email: string
    password: string
  }

  
  export async function loginUser(data: any): Promise<any> {
    const res = await fetch(`${databaseUrl()}/app_users/${encodeURIComponent(data.username)}`, {
      method: "GET",
      headers: {
        Authorization: "Basic " + databaseAuth(),
      },
    })
    let doc = {username: '', email: '', password: ''};
    if (res.status === 200) {
       doc = await res.json()

      const isPasswordValid = await comparePassword(data.password, doc.password)
      if (!isPasswordValid) {
        return { error: { message: "Invalid password" }, user: null }
      }
    } else if (res.status === 404) {
      return { error: { message: `User '${data.username}' not found. Please signup.` }, user: null }
    } else {
      console.error("Unexpected response:", res.status)
      return { error: { message: "Unexpected error" }, user: null }
    }

    const jwt = await encrypt({'username' : doc.username, 'email' : doc.email});
    return {jwt};
  }

  export async function registerUser(user: User): Promise<any> {
    const response = await fetch(databaseUrl() + "/app_users/" + encodeURIComponent(user.username), {
      method: "PUT",
      headers: { "Content-Type": "application/json", Authorization: "Basic " + databaseAuth() },
      body: JSON.stringify(user),
    });
    if (response.status === 409) return { error: { message: "Username already exists." } };
    if (!response.ok) return { error: { message: "Registration failed." } };
    return { jwt: await encrypt({ username: user.username, email: user.email }) };
  }
