from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from ai_engine.classifier import LABELS, ComplaintClassifier, load_corpus, train_and_evaluate
from ai_engine.models import AIPrediction


class Command(BaseCommand):
    help = "Evaluate the classifier (cross-validation on the corpus, plus staff-reviewed production data) and fail below a threshold."

    def add_arguments(self, parser):
        parser.add_argument("--min-macro-f1", type=float, default=0.5)

    def handle(self, *args, **options):
        _, card = train_and_evaluate(load_corpus())
        macro_f1 = card["metrics"]["macro_f1"]
        self.stdout.write(f"Corpus cross-validated macro-F1: {macro_f1:.3f}")

        try:
            reviewed = list(
                AIPrediction.objects.exclude(final_category="")
                .filter(final_category__in=LABELS)
                .values_list("input_text", "final_category")
            )
        except DatabaseError:
            # No migrated database (e.g. a CI job that only checks the model).
            reviewed = []
        if reviewed:
            classifier = ComplaintClassifier()
            correct = sum(
                classifier.predict(text)["category"] == label for text, label in reviewed
            )
            self.stdout.write(
                f"Agreement with {len(reviewed)} staff-reviewed reports: {correct / len(reviewed):.1%}"
            )
        else:
            self.stdout.write("No staff-reviewed reports yet.")

        if macro_f1 < options["min_macro_f1"]:
            raise CommandError(
                f"Macro-F1 {macro_f1:.3f} is below the quality gate {options['min_macro_f1']:.3f}."
            )
        self.stdout.write(self.style.SUCCESS("Quality gate passed."))
