"""Single-threaded, normal-speed Game Boy serial link for two mGBA cores."""

import mgba.gb
from mgba import ffi, lib


class Port(mgba.gb.GBSIODriver):
    def __init__(self, core):
        super().__init__()
        self.io = core._native.memory.io
        self.sio = core._native.sio
        self.timing = ffi.addressof(core._native.timing)
        self.transfers = 0

    # The generated libmgba-py CFFI callbacks use these camel-case names.
    def writeSB(self, value):
        pass

    def writeSC(self, value):
        # The master starts a transfer while its partner waits on external
        # clock. Latch both old SB values before either CPU can run again.
        peer = self.peer
        if value & 0x81 == 0x81 and peer.io[2] & 0x81 == 0x80:
            self.sio.pendingSB = peer.io[1]
            peer.sio.pendingSB = self.io[1]
            peer.receive()
            self.transfers += 1
        return value

    def receive(self):
        # mGBA schedules the internal clock itself. Mirror its eight bit
        # events on the external clock (512 T-cycles, two ticks per cycle).
        self.sio.period = 512
        self.sio.remainingBits = 8
        event = ffi.addressof(self.sio.event)
        lib.mTimingDeschedule(self.timing, event)
        lib.mTimingSchedule(self.timing, event, 1024)


class Cable:
    def __init__(self, first, second):
        self.cores = (first, second)
        a, b = self.ports = Port(first), Port(second)
        a.peer, b.peer = b, a
        self.frame = 0

    def __enter__(self):
        try:
            for core, port in zip(self.cores, self.ports):
                core.attach_sio(port)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        for core, port in zip(self.cores, self.ports):
            lib.GBSIOSetDriver(ffi.addressof(port.sio), ffi.NULL)
            core._link = None
            port.peer = None

    def advance(self, frames: int, left=None, right=None, *, mash=False):
        """Advance one mGBA event at a time and let the peer catch up.

        A whole video frame is too long for the serial handshake. The cores
        start from different clock origins after walking to the counters.
        """
        first, second = self.cores
        a, b = first._core, second._core
        run_a, run_b = a.runLoop, b.runLoop
        ta, tb = (port.timing for port in self.ports)
        now = lib.mTimingGlobalTime
        offset = now(ta) - now(tb)
        for _ in range(frames):
            for core, button in zip(self.cores, (left, right)):
                pressed = button and (not mash or self.frame % 3 == 0)
                core.set_keys(raw=1 << getattr(core, "KEY_" + button.upper()) if pressed else 0)
            frame = first.frame_counter
            while first.frame_counter == frame:
                run_a(a)
                while now(tb) + offset < now(ta):
                    run_b(b)
            self.frame += 1

    def tap(self, left, right, delay=20):
        self.advance(2, left, right)
        self.advance(delay)
