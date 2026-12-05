import json
import unittest

from src.maskedlove_core import parse_incoming_chats


class IncomingChatParsingTests(unittest.TestCase):
    def test_filters_by_latest_message_sender_and_preserves_large_ids(self):
        large_id = 254884972060921249
        chats = {
            "chats": [
                {"id": large_id, "name": "Nika", "unreadMessages": 2},
                {"id": 17, "name": "Marek", "unreadMessages": 0},
                {"id": 18, "name": "Unknown", "unreadMessages": 0},
            ],
            "hasMore": True,
        }
        histories = {
            str(large_id): (200, json.dumps({"messages": [
                {"id": 1, "text": "my earlier message", "isMine": True, "createdAt": 1700000000},
                {"id": 2, "text": "new reply", "isMine": False, "createdAt": 1700000010},
            ]})),
            "17": (200, json.dumps({"messages": [
                {"id": 3, "text": "my last message", "isMine": True, "createdAt": 1700000020},
            ]})),
            "18": (200, json.dumps({"messages": [
                {"id": 4, "text": "direction missing", "createdAt": 1700000030},
            ]})),
        }

        incoming, unknown = parse_incoming_chats(json.dumps(chats), histories)

        self.assertEqual([chat.chat_id for chat in incoming], [str(large_id)])
        self.assertEqual(incoming[0].preview, "new reply")
        self.assertEqual(incoming[0].unread, 2)
        self.assertEqual(unknown, 1)

    def test_ignores_failed_history_and_malformed_ids(self):
        chats = {"chats": [{"id": "12x"}, {"id": 19}]}
        incoming, unknown = parse_incoming_chats(
            json.dumps(chats), {"19": (401, '{"code":"unauthorized"}')}
        )
        self.assertEqual(incoming, [])
        self.assertEqual(unknown, 0)


if __name__ == "__main__":
    unittest.main()
