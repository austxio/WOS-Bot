import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import Step, Task, validate_task


class TaskValidationTests(unittest.TestCase):
    def test_reports_blank_and_missing_templates(self):
        task = Task(
            name="Rewards",
            steps=[
                Step(action="find_and_tap"),
                Step(action="if_found", template="not-here.png"),
            ],
        )

        with TemporaryDirectory() as directory:
            errors = validate_task(task, Path(directory))

        self.assertEqual(len(errors), 2)
        self.assertIn("needs a template image", errors[0])
        self.assertIn("template is missing: not-here.png", errors[1])

    def test_accepts_existing_template(self):
        task = Task(name="Rewards", steps=[Step(action="find_and_tap", template="claim.png")])

        with TemporaryDirectory() as directory:
            Path(directory, "claim.png").touch()
            errors = validate_task(task, Path(directory))

        self.assertEqual(errors, [])
