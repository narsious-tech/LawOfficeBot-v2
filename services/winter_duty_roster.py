"""Read-only Ludhiana urgent-duty reference, winter 2026–27."""
from datetime import date
import re

START = date(2026, 12, 25)
END = date(2027, 1, 1)
SUBORDINATE_ORDER = (
    "https://cdnbbsr.s3waas.gov.in/s3ec03cfcce0621b49c983991ead4c3d4d/"
    "uploads/2026/11/2026112765.pdf"
)

# Inclusive offsets from 25 December. Superior entries are from the order
# supplied by the office; subordinate entries use the court's amended roster.
ROSTERS = {
    "Superior Courts (AD&SJs, Ludhiana)": (
        (0, 2, "Barinder Singh Ramana; Ranjeev Kumar Vishisht"),
        (3, 3, "Barinder Singh Ramana; Harvinder Singh"),
        (4, 4, "Sumit Bhalla; Harvinder Singh"),
        (5, 5, "Sumit Bhalla; Manav"),
        (6, 7, "Raman Kumar; Manav"),
    ),
    "Ludhiana JMIC — Group A": (
        (0, 0, "Simrandeep Singh Sohi"), (1, 2, "Upasna Goyal"),
        (3, 3, "Gurinder Singh"), (4, 5, "Vishi Chawla"), (6, 7, "Manav Garg"),
    ),
    "Ludhiana JMIC — Group B": (
        (0, 0, "Kavita Garg"), (1, 2, "Karanbir Singh Batra"),
        (3, 3, "Rajandeep Kaur Billing"), (4, 5, "Icy Jaswal"), (6, 7, "Shanu Goyal"),
    ),
    "Khanna": ((0, 3, "Sandeep Kaur-I"), (4, 7, "Prabhjot Kaur-II")),
    "Jagraon": ((0, 1, "Gulfam"), (2, 3, "Agyapal Kaur"), (4, 7, "Sakshi Chaudhary")),
    "Samrala": ((0, 1, "Rajinder Singh-I"), (2, 4, "Devnoor Singh"), (5, 7, "Rajinder Pal Singh Gill")),
    "Payal": ((0, 2, "Vakeelan Bibi"), (3, 5, "Himani"), (6, 7, "Satish Kumar Sharma")),
}

DATE_LABELS = ("25 Dec", "26 Dec", "27 Dec", "28 Dec", "29 Dec", "30 Dec", "31 Dec", "1 Jan")


def render_winter_duty_roster(query=""):
    target = None
    if query:
        m = re.fullmatch(r"([0-9]{2})-([0-9]{2})-([0-9]{4})", query.strip())
        try:
            if m is None:
                raise ValueError
            day, month, year = map(int, m.groups())
            target = date(year, month, day)
        except ValueError:
            return "Use /dutyroster or /dutyroster DD-MM-YYYY (example: /dutyroster 30-12-2026)."
        if not START <= target <= END:
            return "That date is outside this roster (25 December 2026–1 January 2027). No duty assignment can be inferred."

    lines = ["📋 LUDHIANA WINTER VACATION DUTY",
             f"{target:%d %B %Y}" if target else "25 December 2026–1 January 2027",
             "Urgent-duty reference only; this does not indicate a regular court working day."]
    for section, spans in ROSTERS.items():
        lines.extend(("", section))
        for first, last, names in spans:
            if target is None:
                period = DATE_LABELS[first]
                if first != last:
                    period += f"–{DATE_LABELS[last]}"
                lines.append(f"• {period}: {names}")
            elif first <= (target - START).days <= last:
                lines.append(f"• {names}")

    lines.extend(("", "Superior Courts: present urgent work to the senior-most judicial officer on duty; "
                  "that officer may handle it or assign it to another AD&SJ.",
                  "Sub-division leave cover (supplied order): Jagraon → senior-most JMIC on duty in Ludhiana; "
                  "Samrala → Khanna; Khanna → Samrala. If both Samrala and Khanna are unavailable, Payal covers.",
                  "Superior Courts source: District & Sessions Judge, Ludhiana order supplied by the office.",
                  "Subordinate Courts: see the amended official roster for police-station groups and check for later amendments:",
                  SUBORDINATE_ORDER))
    if target is None:
        lines.append("For one date: /dutyroster 30-12-2026")
    return "\n".join(lines)
