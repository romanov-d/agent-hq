"""Read-only provider quota normalization and single-flight failure caching."""
import os
from unittest import TestCase
from unittest.mock import patch
from agenthq import quota_rpc

class Quota(TestCase):
    def setUp(self):
        quota_rpc._cache.clear();quota_rpc._last.clear();quota_rpc._inflight.clear()
    def response(self, p=27, s=63):
        return {"result":{"accountId":"fixture-private", "rateLimitsByLimitId":{"codex":{"limitId":"codex","primary":{"usedPercent":p,"resetsAt":10000,"windowDurationMins":300},"secondary":{"usedPercent":s,"resetsAt":30000,"windowDurationMins":10080}}}}}
    def test_exact_windows(self):
        rows=quota_rpc.parse(self.response(),50)
        self.assertEqual([(r["minutes"],r["used"]) for r in rows],[(300,27),(10080,63)])
        self.assertNotIn("fixture-private",str(rows))
    def test_other_bucket_and_invalid_numbers(self):
        raw=self.response(-1,True)
        self.assertEqual(quota_rpc.parse(raw,50),[])
        raw=self.response()
        raw["result"]["rateLimitsByLimitId"]["codex"]["limitId"]="another"
        self.assertEqual(quota_rpc.parse(raw,50),[])
        self.assertEqual(quota_rpc.parse({"error":{"code":-32600}},50),[])
    def test_expired_unknown(self):
        self.assertEqual(quota_rpc.parse(self.response(),40000),[])
    def test_throttle_and_failed_refresh_preserves_old_timestamp(self):
        rows=quota_rpc.parse(self.response(),50)
        with patch("agenthq.codex_install.executable",return_value='/test/codex'),patch("agenthq.quota_rpc.read",side_effect=[rows,[]]) as read,patch("agenthq.quota_rpc.time.monotonic",side_effect=[100,110,170,180]):
            self.assertEqual(quota_rpc.cached(51),rows)
            self.assertEqual(quota_rpc.cached(60),rows)
            self.assertEqual(quota_rpc.cached(620),rows)
            self.assertEqual(quota_rpc.cached(40000),[])
            self.assertEqual(read.call_count,2)
