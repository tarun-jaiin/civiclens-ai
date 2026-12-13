from django.core.management.base import BaseCommand, CommandError

from ai_engine.classifier import LABELS, ComplaintClassifier, load_corpus, train_and_evaluate
from ai_engine.models import AIPrediction


class Command(BaseCommand):
    help = "Train the category classifier, evaluate it with cross-validation and write a versioned artifact."

    def add_arguments(self, parser):
        parser.add_argument(
            "--include-feedback",
            action="store_true",
            help="Add staff-confirmed labels from reviewed AI predictions to the training data.",
        )
        parser.add_argument(
            "--min-macro-f1",
            type=float,
            default=0.0,
            help="Refuse to write the artifact if cross-validated macro-F1 is below this value.",
        )

    def handle(self, *args, **options):
        rows = load_corpus()
        feedback_rows = []
        if options["include_feedback"]:
            feedback_rows = [
                (label, text)
                for label, text in AIPrediction.objects.exclude(final_category="")
                .filter(final_category__in=LABELS)
                .values_list("final_category", "input_text")
            ]
            rows = rows + feedback_rows
        self.stdout.write(
            f"Training on {len(rows)} examples ({len(feedback_rows)} from staff feedback)..."
        )
        model, card = train_and_evaluate(rows)
        card["feedback_examples"] = len(feedback_rows)
        macro_f1 = card["metrics"]["macro_f1"]
        self.stdout.write(f"Cross-validated macro-F1: {macro_f1:.3f}  accuracy: {card['metrics']['accuracy']:.3f}")
        for label, scores in card["metrics"]["per_class"].items():
            self.stdout.write(f"  {label:<16} f1={scores['f1']:.2f}  n={scores['support']}")
        if macro_f1 < options["min_macro_f1"]:
            raise CommandError(
                f"Macro-F1 {macro_f1:.3f} is below the required {options['min_macro_f1']:.3f}; artifact not written."
            )
        ComplaintClassifier().save(model, card)
        ComplaintClassifier.reset_cache()
        self.stdout.write(self.style.SUCCESS(f"Wrote model {card['version']}"))
