import unittest
from agenthq.release_readiness import summary as project_summary

def summary(packet):
    window=packet.pop("qa_receipt_window",{"complete":True})
    return project_summary(packet,window)
from agenthq.review_reports import canonical, digest

class ReleaseReadiness(unittest.TestCase):
    def packet(self, **changes):
        p = dict(attempt=1, base="a"*40, head="b"*40, historical=False,
                 verdict="pass", required=["security"], packet_sha256="e"*64,
                 tests=dict(status="pass",plan_sha256="a"*64),
                 artifacts={"security":{"observed":"pass","origin":"local_runner","report_sha256":"b"*64}})
        return dict(p, **changes)
    def receipt(self,status,head="b"*40):
        return dict(attempt=1,base="a"*40,head=head,kind="api",
                    receipt_sha256="c"*64,result=dict(status=status))
    def test_reviewed_evidence_does_not_authorize_release(self):
        r=summary(self.packet())
        self.assertEqual(r["evidence_state"],"pass")
        self.assertEqual(r["totals"]["pass"],2)
        self.assertFalse(r["release_authorized"])
        self.assertFalse(r["deployment_verified"])
        self.assertEqual(r["human_approval"],"required")
        body=dict(r); h=body.pop("readiness_sha256")
        self.assertEqual(h,digest(canonical(body)))
    def test_red_receipt_not_cleared_by_green_retry(self):
        r=summary(self.packet(qa_receipts=[self.receipt("pass"),self.receipt("fail")]))
        self.assertEqual(r["evidence_state"],"fail")
    def test_historical_and_unwitnessed_incomplete(self):
        self.assertEqual(summary(self.packet(historical=True))["evidence_state"],"incomplete")
        self.assertEqual(summary(self.packet(artifacts={"security":{"observed":"pass","origin":"fixture"}}))["evidence_state"],"incomplete")
    def test_stale_and_observed_are_not_passes(self):
        r=summary(self.packet(verdict="incomplete",qa_receipts=[self.receipt("fail","d"*40),self.receipt("observed")]))
        self.assertEqual(r["evidence_state"],"incomplete")
        self.assertEqual(r["totals"]["fail"],0)
        self.assertEqual(r["totals"]["observed"],1)
    def test_unknown_and_incomplete(self):
        r=summary(self.packet(tests={"status":"unknown","plan_sha256":"a"*64},qa_receipts=[self.receipt("incomplete")]))
        self.assertEqual(r["evidence_state"],"incomplete")
        self.assertEqual(r["totals"]["incomplete"],2)
    def test_truncated_receipt_window_never_green(self):
        r=summary(self.packet(qa_receipt_window={"recorded":21,"displayed":20,"complete":False},qa_receipts=[self.receipt("pass")]*20))
        self.assertEqual(r["evidence_state"],"incomplete")
        self.assertEqual(r["totals"]["incomplete"],1)
