import unittest
from unittest.mock import MagicMock, patch

import consumer


class OffsetSafety(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.msg = self.client.poll.return_value
        self.client.poll.side_effect = [self.msg, AssertionError("Unexpected second poll")]
        self.msg.error.return_value = None
        self.msg.value.return_value = b'{"event_id":"private-marker","amount":"789.12"}'
        self.db = MagicMock()
        self.db.__enter__.return_value = self.db
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.enterContext(patch.object(consumer, "get_consumer", return_value=self.client))
        self.enterContext(patch.object(consumer, "get_db_connection", return_value=self.db))
        self.enterContext(patch.object(consumer, "running", True))

    def test_db_failure_stops_before_next_offset(self):
        self.db.commit.side_effect = RuntimeError("sensitive")
        with self.assertLogs(consumer.logger) as logs, self.assertRaises(SystemExit):
            consumer.main()
        self.client.commit.assert_not_called()
        self.client.poll.assert_called_once()
        self.client.close.assert_called_once()
        self.assertNotRegex(str(logs.output), "sensitive|private-marker|789")

    def test_duplicate_can_commit_after_database(self):
        self.cursor.fetchone.return_value = None
        def finish(**kw):
            self.db.commit.assert_called_once()
            consumer.running = False
        self.client.commit.side_effect = finish
        with self.assertLogs(consumer.logger) as logs:
            consumer.main()
        self.client.commit.assert_called_once_with(message=self.msg, asynchronous=False)
        self.assertIn("Duplicate ignored", str(logs.output))
        self.assertNotIn("private-marker", str(logs.output))

    def test_offset_failure_does_not_skip(self):
        self.client.commit.side_effect = RuntimeError()
        with self.assertLogs(consumer.logger), self.assertRaises(SystemExit):
            consumer.main()
        self.db.commit.assert_called_once()
        self.client.poll.assert_called_once()

    def test_invalid_record_stops_before_db(self):
        self.msg.value.return_value = b"invalid"
        with self.assertLogs(consumer.logger), self.assertRaises(SystemExit):
            consumer.main()
        self.db.commit.assert_not_called()
        self.client.commit.assert_not_called()
