# Demo credentials

Load the demo organisations with `python -m scripts.manage seed-demo` (from `backend/`). Each organisation gets its own database. Names, phone numbers and emails are fictitious demo data.

**Password for every demo account:** `PropDesk@2026`. This is for local demonstrations only; change it before any real use.

## Organisations

| Organisation | What it shows |
|---|---|
| Lakeview Community Management | Sample property **Sorrel Oaks Residency (SOR)** with its ticket history imported, plus **Maple Grove Apartments (MGA)** |
| Harbourline Property Management | A separate organisation with starter categories and renamed roles |
| Skyline Habitat Services | Licence has ended, so every page is blocked |

## Accounts

| Email | Role | Access |
|---|---|---|
| `priya.sharma@lakeview.example` | Helpdesk Executive | SOR + MGA: logs calls, updates tickets |
| `deepak.gowda@lakeview.example` | Helpdesk Executive | SOR |
| `mahesh.naik@lakeview.example` | Field Staff (plumbing) | Own tickets (backup plumber at SOR) |
| `raju.shivanna@lakeview.example` | Field Staff (electrical) | Own tickets (primary electrician at SOR) |
| `ananya.rao@lakeview.example` | Property Manager | SOR only: dashboard, reassignment, escalations, reports |
| `vikram.hegde@lakeview.example` | Property Manager | MGA only |
| `rahul.bhat@lakeview.example` | Regional Manager | Every property; receives senior-level escalations |
| `meera.krishnan@lakeview.example` | Organisation Administrator | Everything, including roles and settings |
| `olivia.price@harbourline.example` | Organisation Administrator | Harbourline only |
| `neha.joshi@skyline.example` | Organisation Administrator | Expired licence |
| `kavya.rao@propdesk.example` | Platform admin + Regional Manager | Organisations & licences console; can switch between Lakeview and Harbourline |

In the demo, the primary plumber at SOR (Venkatesh B) is on leave, so new plumbing calls show the backup assignment.
