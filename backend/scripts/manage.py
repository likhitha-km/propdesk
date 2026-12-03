"""PropDesk management commands.

    python -m scripts.manage migrate                         # registry + every customer database
    python -m scripts.manage seed-demo [--reset]             # demo organisations (see docs/DEMO.md)
    python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv [--commit]
    python -m scripts.manage monitor                         # run the SLA / escalation monitor once
    python -m scripts.manage reports                         # create due daily/monthly reports once
    python -m scripts.manage provision --id acme --name "Acme Homes" --admin-email a@acme.test --admin-name "A Admin"
    python -m scripts.manage platform-admin --email ops@example.com --name "Ops Admin"   # organisations & licences console
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import migrate
from app.db.registry import Account, Customer, Membership, registry_session
from app.db.tenant import tenant_session


async def cmd_migrate(_):
    await migrate.create_database(get_settings().registry_db)
    dbs = await migrate.upgrade_all()
    print(f"Registry and {len(dbs)} customer database(s) are up to date.")


async def cmd_seed(args):
    from scripts.demo_seed import seed
    await seed(reset=args.reset)


async def cmd_import(args):
    from app.modules import migration
    from app.models import Property
    async with registry_session() as reg:
        cust = await reg.get(Customer, args.customer)
    if not cust:
        sys.exit("Unknown organisation.")
    path = Path(args.file)
    data = path.read_bytes()  # read-only: the source file is never modified
    rows = migration.read_rows(path.name, data)
    async with await tenant_session(cust.database_name) as db:
        prop = await db.scalar(select(Property).where(Property.code == args.property.upper()))
        if not prop:
            sys.exit("Unknown property code.")
        res = migration.Resolver(cust.timezone)
        await res.load(db, prop.id)
        results = migration.validate_rows(rows, res)
        s = migration.summarise(results)
        print(f"{path.name}: {s['total']} rows - {s['ready']} ready, {s['warning']} with warnings, {s['skip']} already imported, {s['error']} with errors")
        for r in results:
            if r.messages:
                print(f"  row {r.row_number} {r.ticket_number} [{r.outcome}] " + "; ".join(r.messages))
        if not args.commit:
            print("Validation only. Re-run with --commit to import.")
            return
        out = await migration.import_results(db, prop.id, results, None, path.name)
        from app.modules.ai.service import analyse_imported, train_org_model
        m = await train_org_model(db)
        await db.commit()
    print(f"Imported {out['imported']} tickets ({out['new_residents']} new resident records, {out['new_common_areas']} new common areas).")
    if m:
        print(f"Learned categories from {m.samples} tickets (held-out accuracy {m.accuracy:.0%} category / {m.sub_accuracy:.0%} sub-category).")
    n = await analyse_imported(cust.database_name, cust.id)
    print(f"Sentiment analysed for {n} imported tickets.")


async def cmd_monitor(_):
    from app.jobs.scheduler import _customers, monitor_customer
    for c, lic in await _customers():
        print(c.id, await monitor_customer(c, lic))


async def cmd_reports(_):
    from app.jobs.scheduler import _customers
    from app.modules.reports import scheduled_reports
    for c, lic in await _customers():
        async with await tenant_session(c.database_name) as db:
            print(c.id, await scheduled_reports(db, c.timezone))


async def cmd_provision(args):
    from app.core.security import password_problem
    from app.provisioning import ALL_MODULES, NewCustomer, provision
    pw = args.admin_password or getpass.getpass("Administrator password: ")
    if p := password_problem(pw):
        sys.exit(p)
    await provision(NewCustomer(id=args.id, name=args.name, short_name=(args.short or args.name[:2]).upper(), region=args.region,
                                timezone=args.timezone, plan=args.plan, valid_from=date.today(), valid_until=date.today() + timedelta(days=args.days),
                                max_sites=args.max_sites, max_users=args.max_users, modules=ALL_MODULES, admin_email=args.admin_email,
                                admin_name=args.admin_name, admin_password=pw))
    print(f"Organisation {args.id} provisioned with its own database.")


async def cmd_platform_admin(args):
    """Creates a platform administrator, or gives an existing account platform access."""
    from app.core.security import hash_password, password_problem
    email = args.email.strip().lower()
    async with registry_session() as s:
        acc = await s.scalar(select(Account).where(Account.email == email))
        if acc:
            acc.is_platform_admin = True
            await s.commit()
            print(f"{email} can now open the organisations and licences console.")
            return
        pw = args.password or getpass.getpass("Password: ")
        if p := password_problem(pw):
            sys.exit(p)
        s.add(Account(email=email, password_hash=hash_password(pw), full_name=args.name.strip(), is_platform_admin=True))
        await s.commit()
    print(f"Platform administrator {email} created.")


def main():
    p = argparse.ArgumentParser(prog="manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    s = sub.add_parser("seed-demo")
    s.add_argument("--reset", action="store_true", help="drop and recreate the demo databases")
    i = sub.add_parser("import-history")
    i.add_argument("--customer", required=True)
    i.add_argument("--property", required=True)
    i.add_argument("--file", required=True)
    i.add_argument("--commit", action="store_true")
    sub.add_parser("monitor")
    sub.add_parser("reports")
    pr = sub.add_parser("provision")
    for a in ("--id", "--name", "--admin-email", "--admin-name"):
        pr.add_argument(a, required=True)
    pr.add_argument("--admin-password")
    pr.add_argument("--short", default="")
    pr.add_argument("--region", default="")
    pr.add_argument("--timezone", default="Asia/Kolkata")
    pr.add_argument("--plan", default="Business")
    pr.add_argument("--days", type=int, default=365)
    pr.add_argument("--max-sites", type=int, default=5)
    pr.add_argument("--max-users", type=int, default=50)
    pa = sub.add_parser("platform-admin")
    pa.add_argument("--email", required=True)
    pa.add_argument("--name", required=True)
    pa.add_argument("--password")
    args = p.parse_args()
    fn = {"migrate": cmd_migrate, "seed-demo": cmd_seed, "import-history": cmd_import, "monitor": cmd_monitor, "reports": cmd_reports,
          "provision": cmd_provision, "platform-admin": cmd_platform_admin}[args.cmd]

    async def run():
        from app.core import cache
        from app.db.registry import dispose_registry
        from app.db.tenant import dispose_tenants
        try:
            await fn(args)
        finally:
            await dispose_tenants()
            await dispose_registry()
            await cache.close()
    asyncio.run(run())


if __name__ == "__main__":
    main()
