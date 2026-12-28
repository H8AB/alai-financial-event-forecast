"""Evidence integrity checks using only the bundled fictional case."""
import json
from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "scripts"))
from event_review import digest, review, summary


class Evidence(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((root / 'assets/synthetic-forecast.json').read_text())
        self.obs = json.loads((root / 'assets/synthetic-observations.json').read_text())
        self.a, self.b = self.obs['evidence']

    def result(self):
        blob = json.dumps(self.data).encode()
        return review(blob, dict(self.obs, forecast_sha256=digest(blob)))

    def test_duplicate(self):
        self.a['url'] = 'https://example.org/doc?id=1'
        self.b['url'] = 'https://EXAMPLE.org:443/doc?utm_source=a&id=1#p2'
        with self.assertRaisesRegex(ValueError, 'Repeated source'):
            self.result()
        self.b['url'] = 'https://example.org/doc?id=2'
        self.assertIn('已发生', summary(self.result()))

    def test_future(self):
        self.data['evidence'] = [dict(available_at=self.data['as_of'], published='2026-10-18')]
        with self.assertRaisesRegex(ValueError, 'Publication day'):
            self.result()

    def test_too_early(self):
        self.a.update(published='2024-12-01', published_at='2024-12-01T09:00:00Z')
        with self.assertRaisesRegex(ValueError, 'predates'):
            self.result()

    def test_day_conflict(self):
        self.a.update(published_at='2025-01-03T09:00:00Z')
        with self.assertRaisesRegex(ValueError, 'disagree'):
            self.result()

    def test_exact_timezone(self):
        self.a.update(published_at='2025-01-04T08:00:00+08:00')
        self.assertEqual(self.result()['event']['brier'], .5625)
