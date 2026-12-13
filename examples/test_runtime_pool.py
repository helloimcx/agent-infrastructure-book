import unittest
from runtime_pool import Pool

class PoolTest(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.a = self.pool.acquire('s', 'A', 0, 10)

    def test_exclusive(self):
        self.assertIsNone(self.pool.acquire('s', 'B', 5, 10))
        self.assertTrue(self.pool.commit(self.a, 'a', 5))

    def test_expired(self):
        self.assertFalse(self.pool.commit(self.a, 'late', 10))

    def test_fencing(self):
        b = self.pool.acquire('s', 'B', 10, 10)
        self.assertGreater(b.token, self.a.token)
        self.assertTrue(self.pool.commit(b, 'b', 11))
        self.assertFalse(self.pool.commit(self.a, 'stale', 11))
        self.assertEqual(self.pool.read('s'), 'b')

    def test_separate_sessions(self):
        b = self.pool.acquire('other', 'B', 1, 10)
        self.assertTrue(self.pool.commit(b, 'other', 2))
        self.assertIsNone(self.pool.read('s'))

    def test_invalid_ttl(self):
        with self.assertRaises(ValueError):
            self.pool.acquire('s', 'B', 11, 0)
