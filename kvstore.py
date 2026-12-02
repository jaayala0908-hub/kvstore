# Author: Anthony Ayala (aja0346)
import math
import os
import sys
import time

DB_FILE = "data.db"

OK = "OK"
NIL = ""
EMPTY = "(empty)"


class UsageError(Exception):
    pass


class WrongType(Exception):
    pass


def clone(value):
    if isinstance(value, Table):
        return value.copy()
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return (value[0], clone(value[1]))
    return value


class Table:
    def __init__(self, size=64):
        self.buckets = [[] for _ in range(size)]
        self.count = 0

    @staticmethod
    def _hash(key):
        h = 5381
        for ch in key:
            h = (h * 33 + ord(ch)) & 0xFFFFFFFF
        return h

    def _find(self, key):
        bucket = self.buckets[self._hash(key) % len(self.buckets)]
        for entry in bucket:
            if entry[0] == key:
                return bucket, entry
        return bucket, None

    def get(self, key, default=None):
        _, entry = self._find(key)
        return default if entry is None else entry[1]

    def has(self, key):
        return self._find(key)[1] is not None

    def set(self, key, value):
        bucket, entry = self._find(key)
        if entry is not None:
            entry[1] = value
            return
        bucket.append([key, value])
        self.count += 1
        if self.count > 2 * len(self.buckets):
            self._grow()

    def delete(self, key):
        bucket, entry = self._find(key)
        if entry is None:
            return False
        bucket.remove(entry)
        self.count -= 1
        return True

    def _grow(self):
        old = self.buckets
        self.buckets = [[] for _ in range(len(old) * 2)]
        for bucket in old:
            for key, value in bucket:
                index = self._hash(key) % len(self.buckets)
                self.buckets[index].append([key, value])

    def items(self):
        out = []
        for bucket in self.buckets:
            for key, value in bucket:
                out.append((key, value))
        return out

    def keys(self):
        return [key for key, _ in self.items()]

    def clear(self):
        self.__init__()

    def copy(self):
        new = Table(len(self.buckets))
        for key, value in self.items():
            new.set(key, clone(value))
        return new


class KVStore:
    def __init__(self, path=DB_FILE):
        self.path = path
        self.data = Table()
        self.expires = Table()
        self.in_txn = False
        self.snapshot = None
        self.pending = []
        self._replay()
        self.log = open(path, "a", encoding="utf-8")

    def _replay(self):
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                self.execute(line, replay=True)

    def _write(self, lines):
        for line in lines:
            self.log.write(line + "\n")
        self.log.flush()
        os.fsync(self.log.fileno())

    def _persist(self, line, replay):
        if replay:
            return
        if self.in_txn:
            self.pending.append(line)
        else:
            self._write([line])

    def close(self):
        self.log.close()

    def _live(self, key):
        expiry = self.expires.get(key)
        if expiry is not None and expiry <= time.time():
            self.data.delete(key)
            self.expires.delete(key)
            return None
        return self.data.get(key)

    def _string(self, key):
        entry = self._live(key)
        if entry is None:
            return None
        if entry[0] != "str":
            raise WrongType()
        return entry[1]

    def _container(self, key, kind, create):
        entry = self._live(key)
        if entry is None:
            if not create:
                return None
            entry = (kind, Table() if kind == "hash" else [])
            self.data.set(key, entry)
            self.expires.delete(key)
        elif entry[0] != kind:
            raise WrongType()
        return entry[1]

    def execute(self, line, replay=False):
        line = line.strip()
        if not line:
            return []
        name = line.split(None, 1)[0].lower()
        handler = getattr(self, "cmd_" + name, None)
        if handler is None:
            return ["ERR unknown command"]
        try:
            return handler(line, replay)
        except UsageError:
            return ["ERR wrong number of arguments"]
        except WrongType:
            return ["ERR wrong type"]
        except ValueError:
            return ["ERR value is not a valid number"]

    def cmd_set(self, line, replay):
        parts = line.split(None, 2)
        if len(parts) < 3:
            raise UsageError()
        key, value = parts[1], parts[2]
        self.data.set(key, ("str", value))
        self.expires.delete(key)
        self._persist(line, replay)
        return [OK]

    def cmd_get(self, line, replay):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        value = self._string(parts[1])
        return [NIL if value is None else value]

    def cmd_del(self, line, replay):
        keys = line.split()[1:]
        if not keys:
            raise UsageError()
        removed = 0
        for key in keys:
            if self._live(key) is not None:
                self.data.delete(key)
                self.expires.delete(key)
                removed += 1
        if removed:
            self._persist(line, replay)
        return [str(removed)]

    def cmd_exists(self, line, replay):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        return ["1" if self._live(parts[1]) is not None else "0"]

    def cmd_mset(self, line, replay):
        parts = line.split()
        if len(parts) < 3 or len(parts) % 2 == 0:
            raise UsageError()
        for i in range(1, len(parts), 2):
            self.data.set(parts[i], ("str", parts[i + 1]))
            self.expires.delete(parts[i])
        self._persist(line, replay)
        return [OK]

    def cmd_mget(self, line, replay):
        keys = line.split()[1:]
        if not keys:
            raise UsageError()
        out = []
        for key in keys:
            value = self._string(key)
            out.append(NIL if value is None else value)
        return out

    def cmd_expire(self, line, replay):
        parts = line.split()
        if len(parts) != 3:
            raise UsageError()
        key, seconds = parts[1], float(parts[2])
        if self._live(key) is None:
            return ["0"]
        when = time.time() + seconds
        self.expires.set(key, when)
        self._persist("EXPIREAT %s %r" % (key, when), replay)
        return ["1"]

    def cmd_expireat(self, line, replay):
        if not replay:
            return ["ERR unknown command"]
        parts = line.split()
        if len(parts) != 3:
            raise UsageError()
        if self._live(parts[1]) is not None:
            self.expires.set(parts[1], float(parts[2]))
        return [OK]

    def cmd_ttl(self, line, replay):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        if self._live(parts[1]) is None:
            return ["-2"]
        expiry = self.expires.get(parts[1])
        if expiry is None:
            return ["-1"]
        return [str(max(0, math.ceil(expiry - time.time())))]

    def cmd_range(self, line, replay):
        parts = line.split()
        if len(parts) != 3:
            raise UsageError()
        start = "" if parts[1] == '""' else parts[1]
        end = "" if parts[2] == '""' else parts[2]
        found = []
        for key in self.data.keys():
            if self._live(key) is None:
                continue
            if key >= start and (end == "" or key <= end):
                found.append(key)
        return sorted(found) + ["END"]

    def cmd_begin(self, line, replay):
        if self.in_txn:
            return ["ERR transaction already started"]
        self.snapshot = (self.data.copy(), self.expires.copy())
        self.pending = []
        self.in_txn = True
        return [OK]

    def cmd_commit(self, line, replay):
        if not self.in_txn:
            return ["ERR no transaction"]
        self._write(self.pending)
        self.in_txn = False
        self.snapshot = None
        self.pending = []
        return [OK]

    def cmd_abort(self, line, replay):
        if not self.in_txn:
            return ["ERR no transaction"]
        self.data, self.expires = self.snapshot
        self.in_txn = False
        self.snapshot = None
        self.pending = []
        return [OK]

    def cmd_hset(self, line, replay):
        parts = line.split(None, 3)
        if len(parts) != 4:
            raise UsageError()
        table = self._container(parts[1], "hash", create=True)
        is_new = not table.has(parts[2])
        table.set(parts[2], parts[3])
        self._persist(line, replay)
        return ["1" if is_new else "0"]

    def cmd_hget(self, line, replay):
        parts = line.split()
        if len(parts) != 3:
            raise UsageError()
        table = self._container(parts[1], "hash", create=False)
        if table is None or not table.has(parts[2]):
            return [NIL]
        return [table.get(parts[2])]

    def cmd_hgetall(self, line, replay):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        table = self._container(parts[1], "hash", create=False)
        if table is None or table.count == 0:
            return [EMPTY]
        return ["%s %s" % (k, v) for k, v in sorted(table.items())]

    def _push(self, line, replay, front):
        parts = line.split(None, 2)
        if len(parts) != 3:
            raise UsageError()
        items = self._container(parts[1], "list", create=True)
        if front:
            items.insert(0, parts[2])
        else:
            items.append(parts[2])
        self._persist(line, replay)
        return [str(len(items))]

    def cmd_lpush(self, line, replay):
        return self._push(line, replay, front=True)

    def cmd_rpush(self, line, replay):
        return self._push(line, replay, front=False)

    def _pop(self, line, replay, front):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        items = self._container(parts[1], "list", create=False)
        if items is None or not items:
            return [NIL]
        item = items.pop(0) if front else items.pop()
        if not items:
            self.data.delete(parts[1])
            self.expires.delete(parts[1])
        self._persist(line, replay)
        return [item]

    def cmd_lpop(self, line, replay):
        return self._pop(line, replay, front=True)

    def cmd_rpop(self, line, replay):
        return self._pop(line, replay, front=False)

    def cmd_lrange(self, line, replay):
        parts = line.split()
        if len(parts) != 4:
            raise UsageError()
        items = self._container(parts[1], "list", create=False)
        if items is None:
            return [EMPTY]
        size = len(items)
        start, stop = int(parts[2]), int(parts[3])
        if start < 0:
            start += size
        if stop < 0:
            stop += size
        start = max(start, 0)
        stop = min(stop, size - 1)
        if start > stop:
            return [EMPTY]
        return items[start : stop + 1]

    def _add(self, line, replay, delta):
        parts = line.split()
        if len(parts) != 2:
            raise UsageError()
        current = self._string(parts[1])
        number = (0 if current is None else int(current)) + delta
        self.data.set(parts[1], ("str", str(number)))
        self._persist(line, replay)
        return [str(number)]

    def cmd_incr(self, line, replay):
        return self._add(line, replay, 1)

    def cmd_decr(self, line, replay):
        return self._add(line, replay, -1)

    def cmd_flushdb(self, line, replay):
        self.data.clear()
        self.expires.clear()
        self._persist(line, replay)
        return [OK]


def main():
    store = KVStore()
    try:
        for line in sys.stdin:
            if line.strip().upper() == "EXIT":
                break
            output = store.execute(line)
            if output:
                print("\n".join(output), flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    main()
