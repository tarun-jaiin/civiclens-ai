"""Create demo accounts and a realistic set of reports for the public demo.

All people and reports are fictional. Locations are spread around central
Ahmedabad. Runs without any external API (LLM triage is skipped).
"""

import random
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ai_engine.models import AIPrediction
from ai_engine.triage import record_staff_decision, run_triage
from complaints.models import Complaint, ComplaintHistory

DEMO_STAFF = "demo_staff"
DEMO_RESIDENT = "demo_resident"
DEMO_RESIDENTS = ["resident_asha", "resident_imran", "resident_meera", "resident_karan"]
CENTER = (23.0300, 72.5660)

# (title, description, category chosen by resident, offset metres north, east)
REPORTS = [
    ("Pothole near school gate", "Large pothole outside the primary school gate; children have to walk around it into traffic.", "ROAD_DAMAGE", 120, -80),
    ("Deep pothole at school road", "There is a deep pothole near the school entrance and a scooter fell this morning.", "ROAD_DAMAGE", 150, -60),
    ("Road broken outside school", "Broken road surface near the school gate is dangerous for kids.", "ROAD_DAMAGE", 90, -110),
    ("Garbage not collected", "Door-to-door garbage van has not come to our society for four days and bins are overflowing.", "GARBAGE", -900, 600),
    ("Waste burning behind market", "People are burning plastic waste behind the vegetable market every evening.", "GARBAGE", 1400, -300),
    ("Pipe burst flooding lane", "Water pipe burst near Sundar apartments and the whole lane is flooded since morning.", "WATER_LEAKAGE", -300, -1200),
    ("Leaking valve near park", "Valve chamber near the park overflows every time supply starts, wasting clean water.", "WATER_LEAKAGE", 700, 900),
    ("No water for two days", "Our block has had no running water since Monday and the tanker did not come.", "WATER_SUPPLY", -1500, -400),
    ("Dirty tap water", "Tap water is yellow and smells bad after the pipeline repair; people are falling sick.", "WATER_SUPPLY", -1450, -350),
    ("Streetlight off near hostel", "Street lamp outside the girls hostel has been dark for a week and the road feels unsafe at night.", "STREETLIGHT", 400, 1500),
    ("Lights on during day", "Street lights on the ring road stay on during the whole day.", "STREETLIGHT", 2100, 200),
    ("Signal stuck on red", "Traffic signal at the Paldi junction is stuck on red and causing long queues.", "TRAFFIC_SIGNALS", -600, 300),
    ("Pedestrian signal broken", "Pedestrian crossing signal near the hospital is not working; elderly patients struggle to cross.", "TRAFFIC_SIGNALS", 1000, -1000),
    ("Sewage overflow in lane", "Sewage is overflowing from the chamber into our lane every evening.", "DRAINAGE", -200, 1800),
    ("Waterlogging in underpass", "Knee deep waterlogging in the underpass after one hour of rain.", "DRAINAGE", 1800, 1200),
    ("Open manhole on main road", "Open manhole without a cover on the main road near the bus stop. Someone could fall in at night.", "PUBLIC_SAFETY", 250, 400),
    ("Live wire hanging", "A live electric wire is hanging low near the tea stall and touching the metal fence.", "PUBLIC_SAFETY", -1100, 1100),
    ("Fallen tree blocking footpath", "A large tree fell during the storm and is blocking the footpath.", "PUBLIC_SAFETY", 600, -1700),
    ("Broken bench in garden", "Two benches in the municipal garden are broken.", "OTHER", -1700, 900),
    ("Encroachment on footpath", "Hawkers have occupied the whole footpath outside the station.", "OTHER", 2300, -800),
    ("Paani ki pipeline leak", "Paani ki pipeline leak ho rahi hai outside house number 12, road pe paani bhar gaya.", "OTHER", -320, -1180),
    ("Light pole leaning", "Light pole leaning dangerously after the storm near the temple.", "OTHER", 30, 2200),
    ("Gutter water on road", "Gutter ka paani road par beh raha hai near the masjid, smell is very bad.", "DRAINAGE", -250, 1750),
    ("Stray cattle in market road", "Stray cattle sitting in the middle of the market road causing jams.", "OTHER", 1350, -250),
]

STATUS_FLOW = ["SUBMITTED", "UNDER_REVIEW", "IN_PROGRESS", "RESOLVED"]


def _offset(north_m, east_m):
    return (
        round(CENTER[0] + north_m / 111_320, 6),
        round(CENTER[1] + east_m / (111_320 * 0.9205), 6),
    )


class Command(BaseCommand):
    help = "Create demo accounts and fictional sample reports."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing demo data first.")
        parser.add_argument("--if-empty", action="store_true", help="Do nothing if demo accounts already exist.")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["if_empty"] and User.objects.filter(username=DEMO_STAFF).exists():
            self.stdout.write("Demo data already present.")
            return
        demo_usernames = [DEMO_STAFF, "demo_field_officer", DEMO_RESIDENT, *DEMO_RESIDENTS]
        if options["reset"]:
            User.objects.filter(username__in=demo_usernames).delete()
            User.objects.filter(username__startswith="visitor_").delete()

        staff, _ = User.objects.get_or_create(
            username=DEMO_STAFF, defaults={"is_staff": True, "first_name": "Demo", "last_name": "Operator"}
        )
        staff.set_unusable_password()
        staff.save()
        field_officer, _ = User.objects.get_or_create(
            username="demo_field_officer", defaults={"is_staff": True}
        )
        field_officer.set_unusable_password()
        field_officer.save()
        residents = []
        for username in [DEMO_RESIDENT, *DEMO_RESIDENTS]:
            user, _ = User.objects.get_or_create(username=username)
            user.set_unusable_password()
            user.save()
            residents.append(user)

        rng = random.Random(7)
        now = timezone.now()
        created = 0
        for index, (title, description, chosen_category, north, east) in enumerate(REPORTS):
            latitude, longitude = _offset(north, east)
            owner = residents[index % len(residents)]
            age = timedelta(days=rng.uniform(0.2, 26), hours=rng.uniform(0, 12))
            triage = run_triage(title, description, latitude, longitude, scope=Complaint.objects.all(), persist=False, use_llm=False)
            complaint = Complaint.objects.create(
                user=owner,
                title=title,
                description=description,
                category=chosen_category,
                priority=triage["priority"],
                department=triage["department"],
                latitude=latitude,
                longitude=longitude,
            )
            Complaint.objects.filter(pk=complaint.pk).update(created_at=now - age, updated_at=now - age / 2)
            complaint.refresh_from_db()
            AIPrediction.objects.create(
                complaint=complaint,
                source=triage["source"],
                model_version=triage["model_version"],
                input_text=f"{title}. {description}",
                predicted_category=triage["category"],
                predicted_priority=triage["priority"],
                predicted_department=triage["department"],
                confidence=triage["confidence"],
                needs_human_review=triage["needs_human_review"],
                rationale=" ".join(triage["reasons"]),
                duplicate_candidates=triage["duplicates"],
                latency_ms=triage["latency_ms"],
            )
            ComplaintHistory.objects.create(
                complaint=complaint, actor=owner, event_type="CREATED", new_value="SUBMITTED",
                note="Report submitted by resident.",
            )

            steps = rng.choice([0, 1, 2, 3, 3]) if age.days > 1 else 0
            for step in range(1, steps + 1):
                old, new = STATUS_FLOW[step - 1], STATUS_FLOW[step]
                ComplaintHistory.objects.create(
                    complaint=complaint, actor=staff, event_type="STATUS", old_value=old, new_value=new
                )
            if steps:
                complaint.status = STATUS_FLOW[steps]
                complaint.assigned_to = rng.choice([staff, field_officer])
                # Staff confirm or correct the category; this is the feedback signal.
                if chosen_category == "OTHER" and triage["category"] != "OTHER":
                    complaint.category = triage["category"]
                complaint.save(update_fields=["status", "assigned_to", "category"])
                record_staff_decision(complaint)
            if complaint.status == "RESOLVED" and rng.random() < 0.6:
                complaint.resolution_rating = rng.choice([3, 4, 4, 5, 5])
                complaint.save(update_fields=["resolution_rating"])
            created += 1

        self.stdout.write(self.style.SUCCESS(f"Created {created} demo reports."))
