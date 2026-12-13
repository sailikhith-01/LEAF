import unittest

from unittest.mock import MagicMock, patch

 

from tools.pc_actions import open_app, get_time_now

from agent.brain import LeafAgent

 

 

class TestLeafProject(unittest.TestCase):

    def test_open_app_blocks_unlisted_app(self):

        result = open_app("some_random_unapproved_exe")

        self.assertIn("not in the safe app list", result)

 

    def test_get_time_returns_string(self):

        now_str = get_time_now()

        self.assertIsInstance(now_str, str)

        self.assertGreater(len(now_str), 0)

 

    @patch("agent.brain.OPENROUTER_API_KEY", "test-key")

    @patch("agent.brain.requests.Session.post")

    def test_agent_executes_json_tool_call(self, mock_post):

        mock_resp = MagicMock()

        mock_resp.raise_for_status.return_value = None

        mock_resp.json.return_value = {

            "choices": [{"message": {"content": '{"tool": "get_time", "arg": ""}'}}]

        }

        mock_post.return_value = mock_resp

 

        agent = LeafAgent()

        reply = agent.ask("what time is it?")

        self.assertIn("The time is", reply)

 

 

if __name__ == "__main__":

    unittest.main()

 

