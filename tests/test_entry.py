"""Offline tests: config generation, prompts and checks. Run: python -m unittest."""

import os
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(
    MODEL_NAME="gemini-4-neon",
    MODEL_BASE_URL="http://gateway.test/v1",
    MODEL_API_KEY="k",
)

import checks  # noqa: E402
import prompts  # noqa: E402
import serve  # noqa: E402


class Relay:
  def mcp_url(self, name):
    return f"http://127.0.0.1:1/mcp/{name}"

  def env(self):
    return {"TASK_RELAY_URL": "http://127.0.0.1:1", "OPENAI_API_KEY": "x",
            "MODEL_API_KEY": "x", "GEMINI_API_KEY": "x", "PATH": "/bin"}


def session(servers=()):
  return types.SimpleNamespace(workdir="/app", mcp_servers=list(servers))


class ConfigTest(unittest.TestCase):

  def test_provider_is_chat_completions(self):
    cfg = serve.hermes_config(session(), Relay())
    self.assertEqual(cfg["model"]["default"], "gemini-4-neon")
    self.assertEqual(cfg["model"]["provider"], serve.PROVIDER)
    entry = cfg["providers"][serve.PROVIDER]
    self.assertEqual(entry["api_mode"], "chat_completions")
    self.assertEqual(entry["base_url"], "http://gateway.test/v1")
    self.assertNotIn("anthropic", cfg["providers"])

  def test_task_pieces(self):
    cfg = serve.hermes_config(session([{"name": "tools"}]), Relay())
    self.assertEqual(cfg["terminal"]["backend"], "task")
    self.assertEqual(cfg["agent"]["reasoning_effort"], "high")
    self.assertTrue(cfg["compression"]["enabled"])
    self.assertEqual(cfg["plugins"]["enabled"], ["task_env"])
    self.assertEqual(cfg["mcp_servers"]["tools"]["url"], "http://127.0.0.1:1/mcp/tools")
    self.assertEqual(cfg["auxiliary"]["compression"]["base_url"], "http://gateway.test/v1")

  def test_context_length_is_opt_in(self):
    self.assertNotIn("context_length", serve.model_config()["model"])
    os.environ["CONTEXT_LENGTH"] = "900000"
    try:
      self.assertEqual(serve.model_config()["model"]["context_length"], 900000)
      self.assertEqual(serve.summary_route()["context_length"], 900000)
    finally:
      del os.environ["CONTEXT_LENGTH"]

  def test_env_hides_provider_keys(self):
    env = serve.hermes_env(Relay(), pathlib.Path("/h"), "/app")
    self.assertEqual(env[serve.KEY_ENV], "k")
    self.assertEqual(env["TERMINAL_ENV"], "task")
    for name in ("OPENAI_API_KEY", "MODEL_API_KEY", "GEMINI_API_KEY"):
      self.assertNotIn(name, env)

  def test_run_budget(self):
    self.assertGreaterEqual(serve.run_budget(1), 1)
    self.assertAlmostEqual(serve.run_budget(3600) * 0.8, 3000, delta=1)  # wrap-up 600 s early


class SeamTest(unittest.TestCase):

  def test_prompt_passthrough_by_default(self):
    self.assertEqual(prompts.build_instruction("do it"), "do it")

  def test_prompt_notes(self):
    old = prompts.ENGINEERING_NOTES
    prompts.ENGINEERING_NOTES = "Quote sources."
    try:
      out = prompts.build_instruction("do it")
    finally:
      prompts.ENGINEERING_NOTES = old
    self.assertTrue(out.startswith("Quote sources.") and out.endswith("do it"))

  def test_checks_never_empty_and_never_raise(self):
    self.assertEqual(checks.final_answer(" ok \n", "x"), ("ok", []))
    self.assertEqual(checks.final_answer("", "fallback")[0], "fallback")
    self.assertTrue(checks.final_answer("", "")[0])

    def boom(text):
      raise ValueError("bad")

    checks.CHECKS.append(boom)
    try:
      answer, warnings = checks.final_answer("keep me")
    finally:
      checks.CHECKS.remove(boom)
    self.assertEqual(answer, "keep me")
    self.assertIn("bad", warnings[0])


if __name__ == "__main__":
  unittest.main()
