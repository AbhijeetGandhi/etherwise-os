"""Team — who's doing what? (the cockpit redesign, phase 3, 2026-12-05 —
modules/cockpit/team.py, GET /api/team + /api/team/person).

Pins what the page promises and the laws it lives under:
  * PRIVACY: Payroll/employees.json also holds pay, bank, tax and identity
    fields. Not one of those keys, and not one of their values, may appear in
    either reader's JSON — this file FAILS if one does. Payroll is a monthly
    total only: no payroll row, and no applicant bid (a hire's bid is a rate).
  * one definition per number: the payroll months are the Money tab's rows
    summed by its month key, to the cent, and equal Home's; the Everyone row
    is Home's "Team hours logged" exactly; a person's figure equals the
    entries its drill returns.
  * "—" is not measured, 0 is a real zero: weeks before someone was in Ops
    are None; ClickUp's archived rows never count.
  * joining: from Upwork's own offer mails and the directory; a step is ticked
    only on evidence, and never on evidence belonging to an existing teammate.
  * a job post that lives only as a doc shows ONLY when the doc says posted.
  * a bad drill request is a clean error; `today` can never be set from a URL.

No network and no real files: the Money readers, the registry, Airtable, the
directory and the hiring folder are fixtures.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from core import config, db, registry
from modules.cockpit import data, home, server
from modules.cockpit import team as T

TODAY = "2026-12-05"          # a Saturday; weeks run Mon 7 Sep … Mon 30 Nov

REG = registry.loads_registry("""\
clients:
  -
    id: hermon
    name: Hermon
  -
    id: horizons-aba
    name: Horizons ABA
""")

# the keys and values that must NEVER reach the page (values are fixtures)
SENSITIVE_KEYS = ("gross_salary", "bank_account", "ifsc", "pan", "monthly_tds", "monthly_pt",
                  "aadhaar_number", "address", "date_of_birth", "father_name", "personal_email",
                  "phone", "emergency_contact_name", "emergency_contact_phone",
                  "emergency_contact_relation", "notes", "reporting_manager")


def _secret(i: int) -> dict:
    return {"gross_salary": 98765.43 + i, "bank_account": f"00012345678{i}", "ifsc": f"SECRETIFSC{i}",
            "pan": f"ABCPE123{i}Z", "monthly_tds": 4321.09 + i, "monthly_pt": 208.75 + i,
            "aadhaar_number": f"9999 8888 777{i}", "address": f"{i} Secret Lane, Pune",
            "date_of_birth": f"1990-01-1{i}", "father_name": f"Mr Secretfather{i}",
            "personal_email": f"secret.person{i}@gmail.com", "phone": f"+91 90000 1111{i}",
            "emergency_contact_name": f"Secret Contact {i}", "emergency_contact_phone": f"+91 90000 2222{i}",
            "emergency_contact_relation": "Sibling", "notes": f"SECRET NOTE {i}: raise to 1.5L",
            "reporting_manager": "Abhijeet Gandhi"}


EMPLOYEES = {
    "_comment": "fixture", "company": {"name": "Etherwise"},
    "salary_split": {"basic_pct_secret": 50, "hra_pct_secret": 25},
    "employees": [
        dict(employee_id="E001", name="Jay Pokharna", designation="Senior AI & Automation Engineer",
             status="Active", date_of_joining="2024-06-01", email="jay@etherwise.io", **_secret(1)),
        dict(employee_id="E002", name="Shruti Dhumne", designation="AI & Backend Developer",
             status="Active", date_of_joining="2024-12-01", email="shruti@etherwise.io", **_secret(2)),
        dict(employee_id="E004", name="Sachin Kadam", designation="AI & Automation Engineer",
             status="Active", date_of_joining="2026-03-01", email="sachin@etherwise.io", **_secret(3)),
        dict(employee_id="E006", name="Ajinkya Withdrawn", designation="Trainee",
             status="Withdrawn", date_of_joining="2026-05-18", email="ajinkya@etherwise.io", **_secret(4)),
        dict(employee_id="E007", name="Ankita Mehta", designation="AI & Automation Engineer",
             status="Pending Start", date_of_joining="2026-07-01", email="ankita@etherwise.io", **_secret(5)),
        dict(employee_id="E008", name="Tanmay Abhay Bora", designation="AI & Automation Engineer",
             status="Active", date_of_joining="2026-08-10", email="tanmay@etherwise.io", **_secret(6)),
        dict(employee_id="E009", name="Priya Newhire", designation="AI & Automation Engineer",
             status="Pending Start", date_of_joining="2026-12-15", email="priya@etherwise.io", **_secret(7)),
    ],
}

# the Money drill's own row shape; two October salaries must never show alone
TX = [
    {"dt": "2026-10-28", "m": "2026-10", "cm": "2026-10", "b": "payroll", "u": -1234.56, "s": "IDFC",
     "t": "", "d": "NEFT/SALARY/Jay Pokharna"},
    {"dt": "2026-10-28", "m": "2026-10", "cm": "2026-10", "b": "payroll", "u": -789.01, "s": "IDFC",
     "t": "", "d": "NEFT/SALARY/Shruti"},
    {"dt": "2026-12-01", "m": "2026-11", "cm": "2026-12", "b": "payroll", "u": -1111.11, "s": "IDFC",
     "t": "", "d": "NEFT/SALARY/Ankita"},
    {"dt": "2026-10-03", "m": "2026-10", "cm": "2026-10", "b": "revenue", "u": 4000.0, "w": "Hermon", "s": "Wise-mail"},
    {"dt": "2026-11-03", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 5000.0, "w": "Hermon", "s": "Wise-mail"},
    {"dt": "2026-11-20", "m": "2026-11", "cm": "2026-11", "b": "refund", "u": -100.0, "w": "Hermon", "s": "Wise-mail"},
    {"dt": "2026-12-02", "m": "2026-12", "cm": "2026-12", "b": "revenue", "u": 250.0, "w": "Hermon", "s": "Wise-mail"},
]
MONEY = {"doctor": "GREEN", "blocked": False, "as_of": "2026-12-02", "cash": {"value_usd": 1000.0},
         "revenue": {"month": "2026-12", "month_usd": 250.0, "target_usd": 35000.0, "last_month": "2026-11",
                     "last_month_usd": 4900.0, "last_month_mtd_usd": 0.0, "by_month": []}}
SALARY_PARTS = ("1234.56", "789.01", "NEFT/SALARY")


class FakeAT:
    """Airtable HR, read-only, in memory."""

    def __init__(self, tasks=(), cands=(), fail=False):
        self.tasks, self.cands, self.fail, self.calls = list(tasks), list(cands), fail, []

    def list_records(self, base, table, fields=None, **kw):
        self.calls.append((base, table, tuple(fields or ())))
        if self.fail:
            raise RuntimeError("offline (fixture)")
        return self.tasks if table == T.HR_TABLES["onboarding"] else self.cands


def _ms(day: str, hour: int = 12) -> int:
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time().replace(hour=hour),
                                config.TZ).timestamp() * 1000)


def _keys(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(k)
            _keys(v, out)
    elif isinstance(o, list):
        for v in o:
            _keys(v, out)
    return out


class TeamCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="team-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = self.tmp / "t.db"
        db.migrate(self.path)
        self.emp = self.tmp / "employees.json"
        self.emp.write_text(json.dumps(EMPLOYEES))
        self.hiring = self.tmp / "hiring"
        self.hiring.mkdir()
        (self.hiring / "2026-11-12-vibe-coder-job-post.md").write_text(
            "# Upwork job post — vibe coders\n\n**DRAFT. Not posted.** Drafted in the cofounder chat.\n")
        (self.hiring / "2026-12-01-designer-job-post.md").write_text(
            "# Job post — Brand designer\n\n**POSTED 2026-12-01 on LinkedIn.**\n\nBody.\n")
        (self.hiring / "2026-11-30-dev-job-post.md").write_text(
            "# Job post — developers\n\n**Posted on Upwork.** posting 2120917456605320698\n")
        (self.hiring / "2026-11-20-notes-job-post.md").write_text(
            "# Job post — notes\n\nSome intro.\nLater: it was posted yesterday, they say.\n")
        (self.hiring / "2026-11-18-vibe-coder-applicants.md").write_text(
            "# Applicants: developers\n\n**POSTED 2026-11-12**\n")       # not a job-post doc
        self._seed()
        T._at_cache.update({"at": 0.0, "ttl": 0.0, "data": None})
        self.at = FakeAT(
            tasks=[{"fields": {"Name": "Zara Recent", "Task": "Sign Offer Letter (eSignatures)",
                               "Stage": "Pre-Joining", "Status": "Done", "Notes": "SECRET NOTE 9"}},
                   {"fields": {"Name": "Zara Recent", "Task": "Add to Slack workspace",
                               "Stage": "Pre-Joining", "Status": "To do"}}],
            cands=[{"fields": {"Name": "Ankita Mehta", "Stage": "Offered"}, "createdTime": "2026-06-16T10:00:00.000Z"},
                   {"fields": {"Name": "Zara Recent", "Stage": "Accepted", "Role": "AI & Automation Engineer"},
                    "createdTime": "2026-11-28T10:00:00.000Z"}])
        for p in (mock.patch.object(T, "EMPLOYEES_FILE", self.emp),
                  mock.patch.object(T, "HIRING_DIR", self.hiring),
                  mock.patch.object(T, "_registry", return_value=REG),
                  mock.patch.object(T, "AirtableClient", lambda: self.at),
                  mock.patch("modules.cockpit.data.money", return_value=MONEY),
                  mock.patch("modules.cockpit.data.money_transactions",
                             return_value={"doctor": "GREEN", "blocked": False, "rows": TX, "count": len(TX)})):
            p.start()
        self.addCleanup(mock.patch.stopall)

    # ── fixtures ────────────────────────────────────────────────────────────
    def _seed(self):
        with db.connect(self.path) as c:
            n = [0]

            def entry(user_id, user_name, day, hours, client="hermon", space="Hermon", source="ops", gone=None):
                n[0] += 1
                c.execute(
                    "INSERT INTO hours_entries (id, task_id, task_name, space_id, space_name, folder_name,"
                    " list_name, client_id, user_id, user_name, duration_ms, start_ms, source, gone_at,"
                    " first_seen_at, updated_at, work_day) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"e{n[0]}", "t", f"task {n[0]}", "s", space, "Folder", "Sprint", client, user_id,
                     user_name, int(hours * 3_600_000), _ms(day), source, gone,
                     "2026-12-05 01:00:00", "2026-12-05 01:07:05", day))
            # Jay: in Ops since May; last week 3 + 2.5, this week 4, earlier 5
            entry("jay@etherwise.io", "Jay Pokharna", "2026-05-04", 1.0)
            entry("jay@etherwise.io", "Jay Pokharna", "2026-10-20", 5.0)
            entry("jay@etherwise.io", "Jay Pokharna", "2026-11-24", 3.0)
            entry("jay@etherwise.io", "Jay Pokharna", "2026-11-25", 2.5, client="horizons-aba", space="Horizons ABA")
            entry("jay@etherwise.io", "Jay Pokharna", "2026-12-01", 4.0)
            # archived ClickUp and a row Ops took back: never counted
            entry("jay@etherwise.io", "Jay Pokharna", "2026-11-24", 10.0, source="clickup", gone="2026-12-04 20:00:00")
            entry("jay@etherwise.io", "Jay Pokharna", "2026-11-24", 7.0, gone="2026-12-04 21:00:00")
            # the founder logs time too
            entry("contact@etherwise.io", "Abhijeet Gandhi", "2026-11-26", 1.0)
            # Ankita: the directory says Pending Start; Ops says she works
            entry("ankita@etherwise.io", "Ankita Mehta", "2026-07-02", 2.0)
            entry("ankita@etherwise.io", "Ankita Mehta", "2026-11-27", 2.0)
            # Sachin: first in Ops on 18 Nov — every week before that is not measured
            entry("sachin@etherwise.io", "Sachin Kadam", "2026-11-18", 1.5)
            # someone who left Ops long ago: not the team now
            entry("old@etherwise.io", "Old Timer", "2026-03-02", 3.0)

            def task(tid, name, code, assignees, due=None, created="2026-11-01", status=None):
                c.execute(
                    "INSERT INTO hours_tasks (id, name, status, status_code, space_id, space_name, client_id,"
                    " assignees_json, due_ms, created_ms, url, source, first_seen_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (tid, name, status or code, code, "s", "Hermon", "hermon", json.dumps(assignees),
                     _ms(due) if due else None, _ms(created), f"https://ops.example/t/{tid}", "ops",
                     "2026-12-05 01:00:00", "2026-12-05 01:07:05"))
            task("t1", "Fix the sync", "in_progress", ["Jay Pokharna"], due="2026-11-30")
            task("t2", "Review the board", "to_do", ["Jay Pokharna", "Shruti"])
            task("t3", "Build the portal", "in_progress", ["Tanmay Bora"])
            task("t4", "Old Make scenario", "to_do", ["Alphons Jaimon"])
            task("t5", "Shipped thing", "done", ["Jay Pokharna"])
            task("t6", "Backlog item", "to_do", [])
            task("t7", "Client review", "client_review", ["Jay Pokharna"], created="2026-12-03")

            def event(eid, author, subject, ts, link=None):
                c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, state, permalink)"
                          " VALUES (?,?,?,?,?,?,?,?)", (eid, "email", eid, ts, author, subject, "excluded", link))
            event("o1", "upwork@t.upwork.com", "Huzaifa S. accepted your offer", "2026-12-03T10:40:19+00:00",
                  "https://mail.example/o1")
            event("o2", "donotreply@upwork.com", "Jay P. accepted your offer", "2026-12-02T09:00:00+00:00")
            event("o3", "donotreply@upwork.com", "Randi S. accepted your offer", "2026-09-01T22:53:06+00:00")
            event("s1", "noreply@esignatures.com",
                  "The Etherwise - Contractor Agreement (Upwork) - Huzaifa Shaikh is signed by all parties",
                  "2026-12-03T11:49:48+00:00", "https://mail.example/s1")
            event("s2", "noreply@esignatures.com", "The Etherwise NDA - Someone Else is signed by all parties",
                  "2026-12-03T12:00:00+00:00")
            event("m1", "jay@etherwise.io", "Re: sprint", "2026-12-04T10:00:00+05:30")

            c.execute("INSERT INTO upwork_job_postings (id, title, status, posting_type, created_dt, applicants,"
                      " new_applicants, shortlisted, messaged, offered, hired, pending_invitations, last_seen_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("2120917456605320698", "Claude Code Full-Stack Developer (React, Next js, Supabase, Vercel)",
                       "PUBLISHED", "HOURLY", "2026-11-12T16:31:41.559Z", 2, 1, 1, 1, 0, 2, 0, "2026-12-04 01:35:19"))
            c.execute("INSERT INTO upwork_job_postings (id, title, status, posting_type, created_dt, applicants,"
                      " hired, last_seen_at) VALUES (?,?,?,?,?,?,?,?)",
                      ("111", "LinkedIn Ghostwriter", "FILLED", "HOURLY", "2026-08-21T11:25:27.257Z", 8, 1,
                       "2026-12-04 01:35:19"))
            c.execute("INSERT INTO upwork_job_postings (id, title, status, posting_type, created_dt, applicants,"
                      " hired, last_seen_at) VALUES (?,?,?,?,?,?,?,?)",
                      ("222", "Make.com + HubSpot", "CANCELLED", "HOURLY", "2026-09-01T15:04:03.778Z", 0, 0,
                       "2026-12-04 01:35:19"))
            for aid, nm, st, short, first_seen, last_seen in (
                    ("a1", "Huzaifa S.", "Activated", 1, "2026-11-13 01:35:49", "2026-12-03 01:35:45"),
                    ("a2", "Jay P.", "Created", 0, "2026-11-14 01:35:43", "2026-12-02 01:35:00"),
                    ("a3", "Ayan M.", "Created", 1, "2026-11-13 01:35:49", "2026-12-04 01:35:38"),
                    ("a4", "Gabriel T.", "Created", 0, "2026-11-13 01:35:49", "2026-12-04 01:35:38"),
                    ("a5", "Old A.", "Created", 0, "2026-11-13 01:35:49", "2026-11-20 01:35:00")):
                c.execute("INSERT INTO upwork_applicants (id, job_posting_id, freelancer_name, org_name,"
                          " bid_display, bid_minor, status, annotations_json, shortlisted, cover_snippet,"
                          " first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (aid, "2120917456605320698", nm, "Secret Agency", "USD 6.37", 637, st,
                           json.dumps(["Shortlisted", "Recommended"] if short else ["Recommended"]), short,
                           "I charge 6.37/hr SECRETCOVER", first_seen, last_seen))

    def team(self, **kw):
        return T.team(self.path, TODAY, **kw)

    def person(self, key, **kw):
        return T.team_person(self.path, TODAY, person=key, **kw)


class Privacy(TeamCase):
    """THE HARD RULE: nothing from employees.json beyond the six keys, and no
    individual pay, ever — in either reader's output."""

    def _assert_clean(self, out):
        blob = json.dumps(out)
        keys = _keys(out, set())
        for k in SENSITIVE_KEYS:
            self.assertNotIn(k, keys, f"directory field {k!r} reached the output")
        for k in EMPLOYEES["salary_split"]:
            self.assertNotIn(k, blob)
        for e in EMPLOYEES["employees"]:
            for k in SENSITIVE_KEYS:
                if k == "reporting_manager":          # its value is a teammate's NAME
                    continue
                self.assertNotIn(str(e[k]), blob, f"the value of {e['employee_id']}.{k} reached the output")
        for part in SALARY_PARTS:                     # a single salary payment
            self.assertNotIn(part, blob)
        for part in ("USD 6.37", "637", "6.37", "SECRETCOVER", "Secret Agency", "SECRET NOTE"):
            self.assertNotIn(part, blob)              # bids, cover letters, Airtable notes
        self.assertNotIn("bid", " ".join(keys))

    def test_no_sensitive_key_or_value_in_the_team_json(self):
        self._assert_clean(self.team())

    def test_no_sensitive_key_or_value_in_the_drill_json(self):
        w = self.team()["windows"]["six"]
        for who in ("jay@etherwise.io", "tanmay@etherwise.io", "name:Alphons Jaimon"):
            self._assert_clean(self.person(who, frm=w["frm"], to=w["to"]))

    def test_the_directory_read_keeps_only_six_keys(self):
        d = T._directory()
        self.assertTrue(d["read"])
        for row in d["people"]:
            self.assertEqual(set(row), set(T.DIRECTORY_KEYS))

    def test_a_broken_directory_says_so_without_quoting_it(self):
        self.emp.write_text('{"employees": [{"name": "X", "gross_salary": 55555.5, }')   # bad JSON
        d = T._directory()
        self.assertFalse(d["read"])
        self.assertNotIn("55555", json.dumps(d))
        self.assertIn("JSONDecodeError", d["error"])
        self.assertIn("payroll", self.team())          # the page still draws

    def test_payroll_is_monthly_totals_only(self):
        pay = self.team()["payroll"]
        self.assertEqual(set().union(*(set(m) for m in pay["months"])),
                         {"m", "usd", "in_usd", "share", "current"})


class OneDefinitionPerNumber(TeamCase):
    def test_payroll_months_are_the_money_tabs_to_the_cent(self):
        pay = self.team()["payroll"]
        by = {m["m"]: m["usd"] for m in pay["months"]}
        cents = {}
        for r in TX:
            if r["b"] == "payroll":
                cents[r["m"]] = cents.get(r["m"], 0) + round(r["u"] * 100)
        self.assertEqual(by["2026-10"], cents["2026-10"] / 100)            # -2023.57, two salaries summed
        self.assertEqual(by["2026-11"], -1111.11)                          # paid in Dec, booked to Nov (Money's `m`)
        self.assertEqual(by["2026-12"], 0.0)
        self.assertEqual(len(pay["months"]), 13)
        self.assertEqual(pay["months"][0]["m"], "2025-12")
        self.assertTrue(pay["months"][-1]["current"])
        self.assertEqual(pay["total_usd"], round((-123456 - 78901 - 111111) / 100, 2))
        self.assertEqual(by["2026-10"], -2023.57)
        oct_ = next(m for m in pay["months"] if m["m"] == "2026-10")
        self.assertEqual(oct_["share"], round(100 * 2023.57 / 4000.0, 1))  # of money in, net of refunds
        nov = next(m for m in pay["months"] if m["m"] == "2026-11")
        self.assertEqual(nov["in_usd"], 4900.0)

    def test_payroll_equals_homes_months_to_the_cent(self):
        pay = self.team()["payroll"]
        hm = home._money(self.path, date.fromisoformat(TODAY))
        self.assertEqual([(s["m"], s["payroll"]) for s in hm["months"]],
                         [(m["m"], m["usd"]) for m in pay["months"]])

    def test_payroll_is_hidden_on_a_red_doctor(self):
        with mock.patch("modules.cockpit.data.money_transactions",
                        return_value={"doctor": "RED", "blocked": True, "reds": ["#1 statements reconcile"],
                                      "rows": [], "count": 0}):
            out = self.team()
        self.assertEqual(out["payroll"], {"blocked": True, "doctor": "RED", "reds": ["#1 statements reconcile"]})
        self.assertIn("people", out)                   # hours and hiring are not finance: still drawn

    def test_the_everyone_row_is_homes_team_hours_exactly(self):
        out = self.team()
        hm = home._ops(self.path, date.fromisoformat(TODAY))
        self.assertEqual(out["team_week"], hm["hours_week"])
        self.assertEqual(out["team_week"][-2], 8.5)     # Jay 3 + 2.5, the founder 1, Ankita 2

    def test_a_persons_figure_equals_its_drill_rows(self):
        out = self.team()
        jay = next(p for p in out["people"] if p["key"] == "jay@etherwise.io")
        self.assertEqual((jay["last_week"], jay["this_week"]), (5.5, 4.0))
        for name, figure in (("last_week", jay["last_week"]), ("this_week", jay["this_week"]), ("six", jay["six"])):
            w = out["windows"][name]
            d = self.person("jay@etherwise.io", frm=w["frm"], to=w["to"])
            self.assertEqual(d["hours_total"], figure, name)
            self.assertAlmostEqual(sum(e["h"] for e in d["entries"]), figure, places=2)
        split = jay["weeks_by_client"][-2]
        self.assertEqual(split, [{"client": "Hermon", "h": 3.0}, {"client": "Horizons ABA", "h": 2.5}])

    def test_archived_clickup_and_taken_back_rows_never_count(self):
        d = self.person("jay@etherwise.io", frm="2026-11-24", to="2026-11-24")
        self.assertEqual((d["entries_total"], d["hours_total"]), (1, 3.0))

    def test_gaps_are_the_reports_rule_reused(self):
        out = self.team()
        w = out["windows"]["gaps"]
        self.assertEqual((w["frm"], w["to"]), ("2026-11-21", "2026-12-04"))   # to YESTERDAY
        g = data.hours_gaps(self.path, frm=w["frm"], to=w["to"])
        want = {p["user_id"]: p["missing_days"] for p in g["people"]}
        for p in out["people"]:
            if p["gaps"] is not None and p["key"] in want:
                self.assertEqual(p["gaps"]["missing"], want[p["key"]], p["name"])
        jay = next(p for p in out["people"] if p["key"] == "jay@etherwise.io")
        self.assertEqual((jay["gaps"]["missing"], jay["gaps"]["of"]), (7, 10))


class NotMeasuredIsNotZero(TeamCase):
    def test_weeks_before_someone_was_in_ops_are_none(self):
        out = self.team()
        sachin = next(p for p in out["people"] if p["key"] == "sachin@etherwise.io")
        i18 = out["weeks"].index("2026-11-16")
        self.assertTrue(all(v is None for v in sachin["weeks"][:i18]))
        self.assertEqual(sachin["weeks"][i18], 1.5)
        self.assertEqual(sachin["weeks"][-1], 0.0)      # in Ops, nothing logged: a real zero
        self.assertEqual(sachin["six_weeks_counted"], 2)

    def test_a_week_nobody_logged_is_not_measured_for_anyone(self):
        out = self.team()
        i = out["weeks"].index("2026-11-02")               # no Ops entry from anyone that week
        self.assertIsNone(out["team_week"][i])             # Home's rule
        jay = next(p for p in out["people"] if p["key"] == "jay@etherwise.io")
        self.assertIsNone(jay["weeks"][i])                 # …so never a 0 bar here either
        self.assertEqual(jay["weeks"][out["weeks"].index("2026-11-16")], 0.0)   # Sachin logged: Jay's 0 is real
        self.assertEqual((jay["six"], jay["six_weeks_counted"]), (10.5, 3))

    def test_people_with_no_ops_time_are_not_zeros(self):
        out = self.team()
        tanmay = next(p for p in out["people"] if p["key"] == "tanmay@etherwise.io")
        self.assertFalse(tanmay["in_ops"])
        self.assertTrue(all(v is None for v in tanmay["weeks"]))
        self.assertIsNone(tanmay["six"])
        self.assertIsNone(tanmay["gaps"])
        self.assertEqual(tanmay["open"]["total"], 1)    # "Tanmay Bora" in Ops tasks is the directory's Tanmay

    def test_who_is_on_the_list(self):
        out = self.team()
        keys = [p["key"] for p in out["people"]]
        self.assertIn("contact@etherwise.io", keys)
        self.assertTrue(next(p for p in out["people"] if p["key"] == "contact@etherwise.io")["you"])
        self.assertNotIn("old@etherwise.io", keys)      # left Ops long ago, not in the directory
        self.assertNotIn("ajinkya@etherwise.io", keys)  # withdrawn
        self.assertNotIn("priya@etherwise.io", keys)    # pending start, not in Ops: she is joining
        self.assertIn("ankita@etherwise.io", keys)      # pending start but working: on the list

    def test_open_tasks_by_assignee(self):
        out = self.team()
        jay = next(p for p in out["people"] if p["key"] == "jay@etherwise.io")
        self.assertEqual({k: jay["open"][k] for k in ("total", "progress", "todo", "review", "overdue")},
                         {"total": 3, "progress": 1, "todo": 1, "review": 1, "overdue": 1})
        shruti = next(p for p in out["people"] if p["key"] == "shruti@etherwise.io")
        self.assertEqual(shruti["open"]["total"], 1)    # Ops' bare "Shruti"
        self.assertEqual([(o["name"], o["open"]) for o in out["open_elsewhere"]], [("Alphons Jaimon", 1)])
        self.assertEqual(out["open_unassigned"], 1)
        d = self.person("jay@etherwise.io")
        self.assertEqual(d["tasks_total"], 3)
        self.assertEqual([t["name"] for t in d["tasks"]][0], "Fix the sync")    # in progress first
        self.assertTrue(d["tasks"][0]["overdue"])
        self.assertEqual(self.person("name:Alphons Jaimon")["tasks_total"], 1)


class Joining(TeamCase):
    def test_an_upwork_hire_with_the_evidence_it_has(self):
        j = {p["upwork_name"] or p["name"]: p for p in self.team()["joining"]["people"]}
        h = j["Huzaifa S."]
        self.assertEqual((h["name"], h["started"], h["kind"], h["total"]), ("Huzaifa Shaikh", "2026-12-03", "developer", 9))
        self.assertEqual(h["role"], "Claude Code Full-Stack Developer")
        st = {s["key"]: s for s in h["steps"]}
        self.assertEqual(st["offer"]["state"], "done")
        self.assertEqual(st["offer"]["link"], "https://mail.example/o1")
        self.assertEqual(st["agreement"]["state"], "done")
        self.assertIn("signed by all parties", st["agreement"]["evidence"])
        self.assertEqual(st["nda"]["state"], "open")    # an NDA for SOMEONE ELSE ticks nothing
        self.assertEqual(st["seat"]["state"], "you")
        # no chat read on this database: the chat steps say so, they do not guess
        self.assertEqual((st["invites"]["state"], st["kickoff"]["state"]), ("unknown", "unknown"))
        self.assertIsNone(h["chat"])
        self.assertEqual(h["done"], 2)
        self.assertTrue(h["gates"])
        self.assertNotIn("Randi S.", j)                 # accepted in September: not joining now

    def test_a_new_hire_never_borrows_a_teammates_evidence(self):
        jp = next(p for p in self.team()["joining"]["people"] if p["upwork_name"] == "Jay P.")
        st = {s["key"]: s["state"] for s in jp["steps"]}
        # Jay Pokharna has Ops tasks, Ops time and jay@etherwise.io — none of it is the new Jay's
        self.assertEqual((st["email"], st["ops_task"], st["ops_hours"]), ("open", "open", "open"))

    def test_pending_start_is_joining_only_until_ops_has_their_time(self):
        out = self.team()
        names = [p["name"] for p in out["joining"]["people"]]
        self.assertIn("Priya Newhire", names)
        self.assertNotIn("Ankita Mehta", names)
        pr = next(p for p in out["joining"]["people"] if p["name"] == "Priya Newhire")
        self.assertEqual((pr["kind"], pr["started"], pr["source"]), ("payroll", "2026-12-15", "directory"))
        self.assertTrue(any("Ankita Mehta" in n["text"] and "Pending Start" in n["text"] for n in out["loose_ends"]))

    def test_airtable_rows_replace_the_checklist(self):
        out = self.team()
        z = next(p for p in out["joining"]["people"] if p["name"] == "Zara Recent")
        self.assertEqual((z["steps_from"], z["done"], z["total"]), ("airtable", 1, 2))
        self.assertTrue(out["joining"]["airtable"]["read"])
        fields = {f for _, _, fs in self.at.calls for f in fs}
        self.assertNotIn("Notes", fields)               # never asked for
        self.assertNotIn("Monthly Salary", fields)
        self.assertTrue(any("Ankita Mehta" in n["text"] and "Offered" in n["text"] for n in out["loose_ends"]))

    def test_an_airtable_failure_is_stated_not_fatal(self):
        T._at_cache.update({"at": 0.0, "ttl": 0.0, "data": None})
        out = self.team(_client=FakeAT(fail=True), _use_cache=False)
        a = out["joining"]["airtable"]
        self.assertFalse(a["read"])
        self.assertIn("offline", a["error"])
        self.assertTrue(any(p["upwork_name"] == "Huzaifa S." for p in out["joining"]["people"]))


class HireChats(TeamCase):
    """2026-12-05: "bro why do you need to ask kamran questions are you not
    checking the upwork chats". With the chats read (tests/test_hire_chats.py's
    wire-shaped org), the page answers what it used to ask: Kamran is working
    and waits on a reply; the developers signed the contractor agreement; no
    NDA was sent; Maulik's plan is Jay's to answer."""

    def setUp(self):
        super().setUp()
        from tests.test_hire_chats import seed_chats
        seed_chats(self.path)
        self.out = self.team()
        self.j = {p["name"]: p for p in self.out["joining"]["people"]}

    def steps(self, name):
        return {s["key"]: s for s in self.j[name]["steps"]}

    def test_the_chats_name_hires_no_mail_announced(self):
        # the fixture mail has Huzaifa's offer only; Kamran and Maulik come from their chats
        self.assertIn("Kamran Mumtaz", self.j)
        self.assertIn("Maulik Joshi", self.j)
        k, m = self.j["Kamran Mumtaz"], self.j["Maulik Joshi"]
        self.assertEqual((k["kind"], k["started"], k["total"]), ("upwork", "2026-11-16", 5))
        self.assertEqual((m["kind"], m["role"], m["total"]), ("developer", "Claude Code Full-Stack Developer", 9))
        self.assertEqual(self.out["joining"]["also"], [])

    def test_kamran_is_working_and_waits_on_you(self):
        c = self.j["Kamran Mumtaz"]["chat"]
        self.assertEqual((c["turn"]["owes"], c["turn"]["since"], c["turn"]["card"]), ("you", "2026-12-01", True))
        self.assertEqual((c["last"]["who"], c["last"]["day"]), ("Kamran", "2026-12-01"))
        self.assertTrue(c["last"]["line"].startswith("Hi Abhijeet, thanks for these."))
        self.assertEqual(c["last"]["ask"], "Which do you prefer?")
        self.assertEqual((c["since_hire"]["theirs"], c["since_hire"]["files_theirs"]), (5, 2))
        self.assertTrue(c["room_url"].endswith("/ab/messages/rooms/room_aa38c0757b73200b94207ba6c8825d6b"))
        st = self.steps("Kamran Mumtaz")
        self.assertEqual((st["offer"]["state"], st["offer"]["at"]), ("done", "2026-11-16"))
        self.assertEqual((st["invites"]["state"], st["kickoff"]["state"]), ("done", "done"))
        self.assertEqual((st["agreement"]["note"], st["nda"]["note"]), ("not sent", "not sent"))
        self.assertEqual(self.out["joining"]["chats"]["waiting_on_you"], 1)

    def test_maulik_signed_in_the_chat_and_his_plan_is_jays(self):
        c = self.j["Maulik Joshi"]["chat"]
        self.assertEqual((c["turn"]["owes"], c["turn"]["first"], c["turn"]["card"]), ("teammate", "Jay", False))
        st = self.steps("Maulik Joshi")
        self.assertEqual(st["agreement"]["state"], "done")          # no eSignatures mail in this fixture
        self.assertIn("Done and signed a Agreement", st["agreement"]["evidence"])
        self.assertTrue(st["agreement"]["link"].endswith("room_6e978b9f50b5d7783c74e3c59c32d277"))
        self.assertEqual(st["nda"]["note"], "not sent")
        self.assertIn("job post promised one", st["nda"]["evidence"])
        self.assertEqual((st["invites"]["state"], st["invites"]["note"]), ("open", "email given 3 Dec"))
        self.assertEqual((st["kickoff"]["state"], st["kickoff"]["at"]), ("done", "2026-12-04"))
        self.assertIn("Jay, 4 Dec", st["kickoff"]["evidence"])
        self.assertEqual(c["jobs_invited"]["n"], 3)

    def test_huzaifas_thanks_needs_nothing_and_the_mail_and_chat_agree(self):
        c = self.j["Huzaifa Shaikh"]["chat"]
        self.assertEqual(c["turn"]["owes"], "nobody")
        st = self.steps("Huzaifa Shaikh")
        self.assertEqual(st["agreement"]["state"], "done")
        self.assertIn("signed by all parties", st["agreement"]["evidence"])   # the mail is kept
        self.assertIn("done thanks", st["agreement"]["evidence"])             # and the chat added
        self.assertEqual(st["nda"]["note"], "not sent")
        self.assertEqual(st["kickoff"]["state"], "open")

    def test_no_pay_contact_link_or_file_from_a_chat_reaches_the_page(self):
        blob = json.dumps(self.out)
        for leak in ("$400", "$250", "$10", "kam.work@", "maulik.dev@", "huzaifa.dev@", "X-Amz",
                     "amazonaws", "nola-dev.env", "Eitherwise _", "sick", "untrusted_participant_content",
                     "OFFER-TERMS"):
            self.assertNotIn(leak, blob, leak)
        Privacy._assert_clean(self, self.out)

    def test_an_older_hire_still_shows_who_owes_whom(self):
        with mock.patch.object(T, "JOINING_DAYS", 10):
            out = self.team()
        also = {c["person"]: c for c in out["joining"]["also"]}
        self.assertEqual(set(also), {"Kamran Mumtaz"})
        self.assertEqual(also["Kamran Mumtaz"]["turn"]["owes"], "you")

    def test_the_hires_on_a_post_include_the_chats(self):
        post = self.out["posts"]["open"][0]
        self.assertIn("Maulik J.", [h["name"] for h in post["hires"]])


class JobPosts(TeamCase):
    def test_upworks_counts_and_the_applicants_behind_them(self):
        p = self.team()["posts"]
        self.assertTrue(p["available"])
        self.assertEqual(len(p["open"]), 1)
        o = p["open"][0]
        self.assertEqual((o["applied"], o["not_opened"], o["shortlisted"], o["hired"]), (2, 1, 1, 2))
        self.assertEqual((o["posted"], o["type"]), ("2026-11-12", "Hourly"))
        self.assertEqual(o["listed_now"], 2)            # Ayan + Gabriel, read in the last run
        self.assertEqual(o["shortlisted_now"], 1)
        self.assertEqual([h["name"] for h in o["hires"]], ["Huzaifa S.", "Jay P."])
        states = {a["name"]: a["state"] for a in o["applicants"]}
        self.assertEqual(states["Old A."], "gone")
        self.assertEqual(p["closed_by_status"], {"CANCELLED": 1, "FILLED": 1})

    def test_a_doc_post_shows_only_when_the_doc_says_posted(self):
        docs = self.team()["posts"]["docs"]
        self.assertEqual([(d["file"], d["posted"], d["where"]) for d in docs],
                         [("2026-12-01-designer-job-post.md", "2026-12-01", "LinkedIn")])


class Drill(TeamCase):
    def test_bad_requests_are_clean_errors(self):
        for kw, word in (({"person": ""}, "required"), ({"person": "nobody@x.io"}, "unknown"),
                         ({"person": "name:Nobody"}, "unknown"),
                         ({"person": "jay@etherwise.io", "frm": "2026-13-01", "to": "x"}, "YYYY-MM-DD"),
                         ({"person": "jay@etherwise.io", "frm": "2026-12-01", "to": "2026-11-01"}, "after"),
                         ({"person": "jay@etherwise.io", "frm": "2026-01-01", "to": "2026-12-01"}, "wider")):
            out = T.team_person(self.path, TODAY, **kw)
            self.assertIn(word, out.get("error", ""), kw)
            self.assertEqual(out["entries"], [])


class Routes(TeamCase):
    def test_routes_and_the_param_are_registered(self):
        self.assertIs(server.GET_ROUTES["/api/team"], T.team)
        self.assertIs(server.GET_ROUTES["/api/team/person"], T.team_person)
        self.assertIn("person", server.QUERY_PARAMS)
        import inspect
        for fn in (T.team, T.team_person):
            p = inspect.signature(fn).parameters["today"]
            self.assertNotEqual(p.kind, p.KEYWORD_ONLY)  # a clock, never a URL param

    def test_over_http(self):
        srv = server.make_server("127.0.0.1", 0, self.path, "tok")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]

        def get(path):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-Cockpit-Token": "tok"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode()
        status, body = get("/api/team?today=2020-01-01&_client=x")
        self.assertEqual(status, 200, body)
        out = json.loads(body)
        self.assertNotEqual(out["as_of"], "2020-01-01")
        Privacy._assert_clean(self, out)
        status, body = get("/api/team/person?person=jay%40etherwise.io&frm=2026-11-23&to=2026-11-29")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["hours_total"], 5.5)
        status, body = get("/api/team/person?person=nobody")
        self.assertEqual((status, json.loads(body)["error"]), (200, "unknown person"))


if __name__ == "__main__":
    unittest.main()
