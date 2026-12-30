"""A bounded byte-stream consumer for one already authorized execution/stream.

Keep the prefix for overlap verification; not a persistent or general log server.
"""
class OutputCursor:
    def __init__(self, limit=2048):
        self.limit = limit
        self.data = bytearray()
        self.final_offset = None

    @property
    def offset(self):
        return len(self.data)

    @property
    def complete(self):
        return self.final_offset == self.offset

    def finish(self, final_offset):
        if (type(final_offset) is not int or not self.offset <= final_offset <= self.limit
                or self.final_offset not in (None, final_offset)):
            raise ValueError("inconsistent terminal offset")
        self.final_offset = final_offset

    def accept(self, offset, data):
        if type(offset) is not int or offset < 0 or not isinstance(data, bytes):
            raise ValueError("invalid frame")
        end = offset + len(data)
        if end > self.limit or (self.final_offset is not None and end > self.final_offset):
            raise ValueError("frame exceeds retained output")
        if offset > self.offset:
            return "need_replay"
        overlap = min(len(data), self.offset - offset)
        if self.data[offset:offset + overlap] != data[:overlap]:
            raise ValueError("conflicting replay")
        if overlap == len(data):
            return "duplicate"
        self.data.extend(data[overlap:])
        return "advanced"


if __name__ == "__main__":
    data = "A修复\n".encode()
    cursor = OutputCursor()
    print(cursor.accept(0, data[:2]), cursor.offset)
    print(cursor.accept(4, data[4:]), cursor.offset)
    cursor.finish(len(data))
    print("exit received; complete:", cursor.complete)
    print(cursor.accept(0, data[:4]), cursor.offset)
    print(cursor.accept(4, data[4:]), cursor.offset)
    print("complete:", cursor.complete, "text:", bytes(cursor.data).decode().strip())
