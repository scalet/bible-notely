import unittest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.db import Base
from backend.app.models import Lecture
from backend.app.services import ledger
from backend.app.services.pipeline import next_pending


class FakeCollection:
    def __init__(self, docs=None):
        self.docs = docs or []
        self.updates = []

    def find(self, *_args, **_kwargs):
        return list(self.docs)

    def update_one(self, query, update, upsert=False):
        self.updates.append((query, update, upsert))


class FakeDb(dict):
    def __missing__(self, name):
        self[name] = FakeCollection()
        return self[name]


DELIVERY = {
    "_id": "2026-12-06-culto-manha",
    "delivery_key": "2026-12-06-culto-manha",
    "drive_versions": [
        {"version": "original", "file_id": "ORIG195", "role": "original"},
        {"version": "encoded-full", "file_id": "FULL195", "role": "full"},
        {"version": "reduzido", "file_id": "RED195", "role": "reduced"},
        {"version": "v2", "file_id": "FINAL195", "role": "overlay-final"},
    ],
}


class LedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        ledger.reset()
        self.fake = FakeDb({ledger.DELIVERIES: FakeCollection([DELIVERY])})
        self._database = ledger._database
        ledger._database = lambda: self.fake
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()

    def tearDown(self) -> None:
        ledger._database = self._database
        ledger.reset()

    def _lecture(self, file_id: str, day: int, status: str = "pending") -> Lecture:
        lecture = Lecture(
            drive_file_id=file_id,
            drive_folder_id="f",
            drive_path="p",
            video_filename=f"{file_id}.mp4",
            transcript_filename=f"{file_id}.txt",
            summary_filename=f"{file_id}-resumo.pdf",
            lecture_date=date(2026, 12, day),
            status=status,
        )
        self.db.add(lecture)
        self.db.commit()
        return lecture

    def test_delivered_original_and_derived_versions_leave_the_queue(self) -> None:
        delivered = self._lecture("ORIG195", 6)
        for derived in ("FULL195", "RED195", "FINAL195"):
            self._lecture(derived, 6)
        fresh = self._lecture("NEW196", 13)
        self.assertEqual(next_pending(self.db).id, fresh.id)
        self.db.delete(fresh)
        self.db.commit()
        self.assertIsNone(next_pending(self.db))
        self.db.refresh(delivered)
        self.assertEqual(delivered.status, "excluded")
        self.assertIn("2026-12-06-culto-manha", delivered.error)
        statuses = {row.status for row in self.db.query(Lecture)}
        self.assertEqual(statuses, {"excluded"})

    def test_exclusion_does_not_overwrite_the_registry_record(self) -> None:
        self._lecture("ORIG195", 6)
        next_pending(self.db)
        self.assertEqual(self.fake[ledger.LECTURES].updates, [])

    def test_registry_down_keeps_the_queue_working(self) -> None:
        ledger._database = lambda: None
        ledger.reset()
        lecture = self._lecture("ORIG195", 6)
        self.assertEqual(next_pending(self.db).id, lecture.id)

    def test_push_stage_upserts_by_drive_file_id(self) -> None:
        lecture = self._lecture("NEW196", 13, status="transcribing")
        self.assertTrue(ledger.push_stage(lecture))
        query, update, upsert = self.fake[ledger.LECTURES].updates[0]
        self.assertEqual(query, {"_id": "NEW196"})
        self.assertTrue(upsert)
        self.assertEqual(update["$set"]["status"], "transcribing")

    def test_disabled_without_mongo_url(self) -> None:
        ledger._database = self._database
        self.assertFalse(ledger.enabled())
        self.assertEqual(ledger.load_delivered().originals, {})


if __name__ == "__main__":
    unittest.main()
