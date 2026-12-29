"""Finite read contract and malformed observation stop behavior."""
import sys
from pathlib import Path
import unittest
from unittest.mock import AsyncMock
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'addons/psegli-automation'))
from recovery_decision import observe_document

class DecisionContract(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_observation_never_grants_permission(self):
        for value in (None, {}, {'matched_category':'PRIVATE','form_ready':True},
                      {'matched_category':'none','form_ready':1}):
            decision=await observe_document(SimpleNamespace(evaluate=AsyncMock(return_value=value)),'identity')
            self.assertEqual(decision.matched_category,'unknown')
            self.assertEqual(decision.stop_stage,'document_unclassified')
            self.assertFalse(decision.form_ready)

    async def test_success_candidate_receipt_retains_only_fixed_decision_fields(self):
        import test_integration_recovery as integration
        harness=integration.RecoveryHTTP(methodName='runTest')
        await harness.asyncSetUp()
        self.addCleanup(harness.doCleanups)
        receipt={'operation_id':'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                 'document_class':'identity','matched_category':'none','raw':'PRIVATE'}
        candidate=harness.module.SessionCandidate('MM_SID=fixture',receipt)
        self.assertEqual(candidate.receipt, {k:v for k,v in receipt.items() if k!='raw'})
        self.assertNotIn('PRIVATE',repr(candidate))
