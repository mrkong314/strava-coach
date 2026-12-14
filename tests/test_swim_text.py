"""Swim text -> intervals.icu steps. Run: python -m unittest discover tests"""
import os
import sys
import datetime as dt
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import push_workouts as pw  # noqa: E402

TEXT = """Pool length: 25 m

Warm up
300 m freestyle easy, 20 s rest

Drills
2 x 50 m catch-up drill, 15 s rest
2 x 50 m fingertip drag drill, 15 s rest

Main set
4 x 200 m freestyle smooth, 20 s rest

Cool down
200 m freestyle easy"""

TEXT2 = """Pool length: 25 m

Warm up
300 m freestyle easy
Rest 20 seconds

Drills
2 x 50 m catch-up drill, 15 seconds rest between each
Rest 15 seconds
2 x 50 m fingertip drag drill, 15 seconds rest between each
Rest 15 seconds

Main set
4 x 200 m freestyle smooth, 20 seconds rest between each
Rest 20 seconds

Cool down
200 m freestyle easy"""

TEXT3 = """Pool length: 25 m

Warm up
1 x 300 m freestyle easy on 20s rest

Drills
2 x 50 m catch-up drill easy on 15s rest
2 x 50 m fingertip drag drill easy on 15s rest

Main set
4 x 200 m freestyle easy on 20s rest

Cool down
1 x 200 m freestyle easy"""

STEPS = """pool length: 25m

Warmup
- Freestyle easy 300mtr
- 20s Rest

Drills
- Catch-up drill 50mtr
- 15s Rest
- Catch-up drill 50mtr
- 15s Rest
- Fingertip drag drill 50mtr
- 15s Rest
- Fingertip drag drill 50mtr
- 15s Rest

Main
- Freestyle smooth 200mtr
- 20s Rest
- Freestyle smooth 200mtr
- 20s Rest
- Freestyle smooth 200mtr
- 20s Rest
- Freestyle smooth 200mtr
- 20s Rest

Cooldown
- Freestyle easy 200mtr"""


def event(summary, description):
    return {"id": "abc", "summary": summary, "description": description,
            "start": {"date": "2026-12-17"}}


class SwimText(unittest.TestCase):
    def setUp(self):
        pw.SWIM_TEXT_ERRORS.clear()

    def test_translates(self):
        self.assertEqual(pw.swim_text_to_steps(TEXT), STEPS)

    def test_explicit_rests(self):
        self.assertEqual(pw.swim_text_to_steps(TEXT2), STEPS)

    def test_stray_digit_line_reported(self):
        with self.assertRaises(pw.SwimTextError):
            pw.swim_text_to_steps(TEXT2.replace("Rest 20 seconds", "Rest 20"))

    def test_form_wording(self):
        want = (STEPS.replace("Catch-up drill", "Catch-up drill easy")
                .replace("Fingertip drag drill", "Fingertip drag drill easy")
                .replace("Freestyle smooth", "Freestyle easy"))
        self.assertEqual(pw.swim_text_to_steps(TEXT3), want)

    def test_payload(self):
        ev = event("Swim - Technique 40min (no gear) [FORM saved 14 Dec]", TEXT)
        self.assertTrue(pw.should_push(ev, dt.date(2026, 12, 14)))
        p = pw.build_payload(ev)
        self.assertEqual(p["type"], "Swim")
        self.assertEqual(p["name"], "Swim - Technique 40min")
        self.assertEqual(p["description"], STEPS)
        self.assertEqual(pw.SWIM_TEXT_ERRORS, [])

    def test_step_syntax_unchanged(self):
        body = STEPS + "\n\nName: Swim technique 40min"
        p = pw.build_payload(event("Swim - Technique 40min (no gear)", body))
        self.assertEqual(p["description"], body)
        self.assertEqual(p["name"], "Swim technique 40min")

    def test_bad_line_reported(self):
        bad = TEXT.replace("200 m freestyle easy", "200 freestyle easy")
        p = pw.build_payload(event("Swim - Technique 40min (no gear)", bad))
        self.assertEqual(p["description"], bad)
        self.assertEqual(len(pw.SWIM_TEXT_ERRORS), 1)

    def test_ride_untouched(self):
        body = "Warmup\n- 10m ramp 50-70%\n\nMain\n- 40m 65%\n\nName: Easy ride 50min"
        p = pw.build_payload(event("Ride - Easy 50min", body))
        self.assertEqual(p["description"], body)
        self.assertEqual(p["name"], "Easy ride 50min")


if __name__ == "__main__":
    unittest.main()
