import os
import tempfile
import time
import unittest

from kvstore import KVStore, Table, NIL, OK


class KVTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "data.db")
        self.db = KVStore(self.path)

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def cmd(self, line):
        return self.db.execute(line)

    def reopen(self):
        self.db.close()
        self.db = KVStore(self.path)

    def test_set_get(self):
        self.assertEqual(self.cmd("SET a hello world"), [OK])
        self.assertEqual(self.cmd("GET a"), ["hello world"])
        self.assertEqual(self.cmd("GET missing"), [NIL])

    def test_last_write_wins(self):
        self.cmd("SET a 1")
        self.cmd("SET a 2")
        self.assertEqual(self.cmd("GET a"), ["2"])

    def test_persistence(self):
        self.cmd("SET a 1")
        self.cmd("SET a 2")
        self.reopen()
        self.assertEqual(self.cmd("GET a"), ["2"])

    def test_del_exists(self):
        self.cmd("SET a 1")
        self.assertEqual(self.cmd("EXISTS a"), ["1"])
        self.assertEqual(self.cmd("DEL a"), ["1"])
        self.assertEqual(self.cmd("EXISTS a"), ["0"])
        self.reopen()
        self.assertEqual(self.cmd("GET a"), [NIL])

    def test_mset_mget(self):
        self.cmd("MSET a 1 b 2")
        self.assertEqual(self.cmd("MGET a b c"), ["1", "2", NIL])

    def test_expire_and_ttl(self):
        self.cmd("SET a 1")
        self.assertEqual(self.cmd("TTL a"), ["-1"])
        self.assertEqual(self.cmd("EXPIRE a 100"), ["1"])
        self.assertTrue(0 < int(self.cmd("TTL a")[0]) <= 100)
        self.reopen()
        self.assertTrue(0 < int(self.cmd("TTL a")[0]) <= 100)
        self.assertEqual(self.cmd("TTL nothing"), ["-2"])

    def test_expired_key_disappears(self):
        self.cmd("SET a 1")
        self.cmd("EXPIRE a 1")
        time.sleep(1.2)
        self.assertEqual(self.cmd("GET a"), [NIL])

    def test_range(self):
        self.cmd("MSET a 1 b 2 c 3")
        self.assertEqual(self.cmd("RANGE a b"), ["a", "b", "END"])
        self.assertEqual(self.cmd("RANGE x z"), ["END"])

    def test_range_open_ended(self):
        self.cmd("MSET a 1 b 2 c 3")
        self.assertEqual(self.cmd('RANGE b ""'), ["b", "c", "END"])
        self.assertEqual(self.cmd('RANGE "" b'), ["a", "b", "END"])

    def test_transaction_commit(self):
        self.cmd("BEGIN")
        self.cmd("SET a 1")
        self.cmd("COMMIT")
        self.reopen()
        self.assertEqual(self.cmd("GET a"), ["1"])

    def test_transaction_abort(self):
        self.cmd("SET keep yes")
        self.cmd("BEGIN")
        self.cmd("SET a 1")
        self.cmd("DEL keep")
        self.cmd("ABORT")
        self.assertEqual(self.cmd("GET a"), [NIL])
        self.assertEqual(self.cmd("GET keep"), ["yes"])
        self.reopen()
        self.assertEqual(self.cmd("GET a"), [NIL])

    def test_hash(self):
        self.assertEqual(self.cmd("HSET h f v"), ["1"])
        self.assertEqual(self.cmd("HGET h f"), ["v"])
        self.assertEqual(self.cmd("HGETALL h"), ["f v"])
        self.reopen()
        self.assertEqual(self.cmd("HGET h f"), ["v"])

    def test_list(self):
        self.cmd("RPUSH l a")
        self.cmd("RPUSH l b")
        self.cmd("LPUSH l z")
        self.assertEqual(self.cmd("LRANGE l 0 -1"), ["z", "a", "b"])
        self.assertEqual(self.cmd("LRANGE l 1 1"), ["a"])

    def test_pop(self):
        self.cmd("RPUSH l a")
        self.cmd("RPUSH l b")
        self.assertEqual(self.cmd("LPOP l"), ["a"])
        self.assertEqual(self.cmd("RPOP l"), ["b"])
        self.assertEqual(self.cmd("LPOP l"), [NIL])

    def test_counters(self):
        self.assertEqual(self.cmd("INCR n"), ["1"])
        self.assertEqual(self.cmd("INCR n"), ["2"])
        self.assertEqual(self.cmd("DECR n"), ["1"])
        self.cmd("SET s abc")
        self.assertTrue(self.cmd("INCR s")[0].startswith("ERR"))

    def test_flushdb(self):
        self.cmd("SET a 1")
        self.cmd("FLUSHDB")
        self.reopen()
        self.assertEqual(self.cmd("GET a"), [NIL])

    def test_table_many_keys(self):
        table = Table()
        for i in range(1000):
            table.set("k%d" % i, i)
        self.assertEqual(table.count, 1000)
        self.assertEqual(table.get("k500"), 500)
        self.assertTrue(table.delete("k500"))
        self.assertFalse(table.has("k500"))


if __name__ == "__main__":
    unittest.main()
