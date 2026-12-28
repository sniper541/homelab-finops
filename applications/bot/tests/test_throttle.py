import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"app"))
from throttle import FloodGuard, ApplicationHandlerStop


class Limits(unittest.IsolatedAsyncioTestCase):
    def test_isolation_refill_cancel_and_bound(self):
        guard = FloodGuard()
        for _ in range(12):
            self.assertEqual(guard.check(1,False,100),(True,False))
        self.assertEqual(guard.check(1,False,100),(False,True))
        self.assertEqual(guard.check(1,False,100),(False,False))
        self.assertEqual(guard.check(1,True,100),(True,False))
        self.assertEqual(guard.check(1,True,100),(False,False))
        self.assertEqual(guard.check(2,False,100),(True,False))
        self.assertEqual(guard.check(1,False,101),(True,False))
        for i in range(5000):
            guard.check(i,False,110)
        self.assertEqual(len(guard.buckets),4096)
        guard.check(1,False,411)
        self.assertEqual(len(guard.buckets),1)

    async def test_callback_stop_before_dispatch(self):
        guard = FloodGuard()
        query = SimpleNamespace(answer=AsyncMock())
        update = SimpleNamespace(message=None,callback_query=query,effective_user=SimpleNamespace(id=1))
        with patch("throttle.monotonic",return_value=10):
            for _ in range(12):
                await guard(update,None)
            for _ in range(4):
                with self.assertRaises(ApplicationHandlerStop):
                    await guard(update,None)
            query.answer.assert_awaited_once()
