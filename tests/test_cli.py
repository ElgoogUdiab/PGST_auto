"""Run the public command exactly as a user would from a clean repo."""
import json
import subprocess
import sys
import unittest

from runner import ROOT


class PlayerCommand(unittest.TestCase):
    def test_fresh_failure_through_real_stdio(self):
        cmd = [sys.executable, "-X", "utf8", "-B", "-m", "runner", "simulate",
               "--seed", "158000093", "--stdio", "--quiet"]
        proc = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf8",
                              capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual((result["backend"], result["outcome"], result["turns"]),
                         ("sim99", "loss", 4))
        self.assertTrue(result["fresh"] and result["stdio"] and result["after5"])
        self.assertEqual(result["actions"], 21)
