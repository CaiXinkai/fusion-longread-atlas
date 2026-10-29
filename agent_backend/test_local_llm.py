import unittest
from unittest.mock import patch

try:
    from app import ChatRequest, local_llm_answer
    BACKEND_AVAILABLE = True
except ModuleNotFoundError:
    BACKEND_AVAILABLE = False


@unittest.skipUnless(BACKEND_AVAILABLE, "optional backend dependencies are not installed")
class LocalLlmTests(unittest.TestCase):
    def test_plain_conversation_uses_local_model(self):
        response = {"message": {"role": "assistant", "content": "你好，我是融合图谱助手。"}}
        with patch("app.ollama_chat", return_value=response):
            result = local_llm_answer(ChatRequest(message="你好", language="zh"))
        self.assertEqual(result.mode, "local_llm")
        self.assertIn("融合图谱", result.answer)
        self.assertEqual(result.tools_used, [])

    def test_model_can_call_only_registered_tool_dispatcher(self):
        model_responses = [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "function": {"name": "overview", "arguments": {}},
                    }],
                },
            },
            {"message": {"role": "assistant", "content": "数据库概况已返回。"}},
        ]
        with patch("app.ollama_chat", side_effect=model_responses), patch(
            "app.execute_tool", return_value={"gene_pair": 10, "isoform": 20}
        ) as execute:
            result = local_llm_answer(ChatRequest(message="数据库有多大？", language="zh"))
        execute.assert_called_once_with("overview", {})
        self.assertEqual(result.tools_used, ["overview"])
        self.assertEqual(result.mode, "local_llm")

    def test_unknown_tool_is_rejected(self):
        response = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "function": {"name": "run_sql", "arguments": {"sql": "DROP TABLE sample"}},
                }],
            },
        }
        with patch("app.ollama_chat", return_value=response):
            with self.assertRaises(ValueError):
                local_llm_answer(ChatRequest(message="删除数据", language="zh"))


if __name__ == "__main__":
    unittest.main()
