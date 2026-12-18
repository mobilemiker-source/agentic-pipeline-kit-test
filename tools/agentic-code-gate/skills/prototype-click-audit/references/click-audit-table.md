# Click audit table

| # | Screen | Control | Expected | Observed | Request sent? | Console error? | Class |
|---|---|---|---|---|---|---|---|
| 1 | Claims list | "Export CSV" | File downloads with the filtered rows | Nothing happens | No | No | Painted |
| 2 | Claims list | Sort by amount | Rows re-order | Rows re-order | No (client-side) | No | Local only (fine) |
| 3 | Claim detail | "Approve" | Status saved, survives reload | Green "Approved" message; status back to "Pending" after reload | No | No | Painted |
| 4 | Claim detail | Notes, then "Save" | Note saved | Note saved | POST /api/notes 200 | No | Live |

Class definitions: **Live** (a request went out and the screen reflects the response), **Local only** (changes the screen without a request: fine for tabs and sorting, a defect for Save/Submit/Approve), **Painted** (nothing happens, or a success message with no request behind it).

Failure drills to run last: empty required field, text where a number belongs, a negative number, the network turned off then Save. Record what the screen says each time.
