"""Verify pitch deletion is authorized by the stored creator UID."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import app as site


class PitchDeletionTests(unittest.TestCase):
    def setUp(self):
        self.client = site.app.test_client()
        self.db = MagicMock()
        self.users = self.db.collection.return_value
        self.pitch_ref = MagicMock()
        self.user_ref = MagicMock()
        self.user_ref.get.return_value = SimpleNamespace(
            exists=True, to_dict=lambda: {"pitchId": "pitch"},
        )
        self.pitch_ref.get.return_value = SimpleNamespace(
            exists=True, to_dict=lambda: {"ownerUid": "creator", "members": ["creator", "collaborator"]},
        )
        self.users.document.side_effect = lambda key: self.pitch_ref if key == "pitch" else self.user_ref
        self.users.where.return_value.stream.return_value = []
        db_patch = patch.object(site, "db", self.db)
        db_patch.start()
        self.addCleanup(db_patch.stop)

    def sign_in(self, uid):
        with self.client.session_transaction() as session:
            session["user"] = {"uid": uid, "role": "participant"}

    def test_collaborator_cannot_delete_pitch(self):
        self.sign_in("collaborator")
        response = self.client.delete("/api/pitch")
        self.assertEqual(response.status_code, 403)
        self.pitch_ref.update.assert_not_called()
        self.user_ref.set.assert_not_called()
        self.users.where.assert_not_called()

    def test_creator_can_delete_pitch(self):
        self.sign_in("creator")
        response = self.client.delete("/api/pitch")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.pitch_ref.update.call_args.args[0]["deleted"])
        self.assertEqual(self.pitch_ref.update.call_args.args[0]["deletedBy"], "creator")

    def test_guest_cannot_delete_pitch(self):
        self.assertEqual(self.client.delete("/api/pitch").status_code, 401)
        self.pitch_ref.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
