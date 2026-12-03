"""Controlled, separate profiling samples for review experiment 3.

This helper is not enabled by the experiment-1 acquisition. Profiling results
must be labelled as instrumented runs, separate from throughput acquisition.
Flat instruction-pointer samples support per-function event attribution; they
do not measure exact cycles per call or prove which instruction caused a miss.
"""

import os
from pathlib import Path
import select
import signal
import subprocess
import time


EVENT_PERIODS = {'cycles': 10000003, 'cache-misses': 100003}


def acknowledged(message):
    return len(message) > 3 and message[-1:] in (b'\0', b'\n') and message.rstrip(b'\0\n') == b'ack'


class Profile:
    def __init__(self, event, cpus, output):
        if event not in EVENT_PERIODS:
            raise ValueError('profiling supports only cycles or cache-misses')
        self.event = event
        self.output = Path(output)
        if self.output.exists():
            raise ValueError('refusing to overwrite a profiling directory')
        self.output.mkdir(parents=True)
        self.read_ctl, self.write_ctl = os.pipe()
        self.read_ack, self.write_ack = os.pipe()
        self.log = (self.output / 'record.log').open('w')
        self.command = [
            'perf', 'record', '-a', '-C', cpus, '-e', event,
            '-c', str(EVENT_PERIODS[event]), '-P', '--sample-cpu', '-T',
            '--no-buildid-cache', '--buildid-all', '-D', '-1',
            '--control', f'fd:{self.read_ctl},{self.write_ack}',
            '-o', str(self.output / 'perf.data'),
        ]
        self.process = None
        self.enabled_ns = self.disabled_ns = None
        try:
            self.process = subprocess.Popen(self.command, pass_fds=(self.read_ctl, self.write_ack),
                                            stdout=self.log, stderr=subprocess.STDOUT)
        except BaseException:
            self.close()
            raise

    def control(self, message):
        if message not in ('enable', 'disable'):
            raise ValueError('unsupported profiler control command')
        os.write(self.write_ctl, (message + '\n').encode())
        ready = select.select([self.read_ack], [], [], 10)[0]
        ack = os.read(self.read_ack, 4096) if ready else b''
        if not acknowledged(ack):
            raise RuntimeError(f'profiler did not acknowledge {message}: {ack!r}')
        timestamp = time.monotonic_ns()
        if message == 'enable':
            self.enabled_ns = timestamp
        else:
            self.disabled_ns = timestamp

    def stop(self):
        if self.process is None:
            return
        try:
            if self.process.poll() is None:
                self.process.send_signal(signal.SIGINT)
            status = self.process.wait(timeout=15)
            if status not in (0, 130, -signal.SIGINT):
                raise RuntimeError(f'profiler failed with status {status}')
        finally:
            try:
                if self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=5)
            finally:
                self.close()

    def close(self):
        for name in ('read_ctl', 'write_ctl', 'read_ack', 'write_ack'):
            descriptor = getattr(self, name, None)
            if descriptor is not None:
                os.close(descriptor)
                setattr(self, name, None)
        self.log.close()

    def metadata(self):
        if self.enabled_ns is None or self.disabled_ns is None or self.disabled_ns <= self.enabled_ns:
            raise RuntimeError('profile does not have a completed measurement interval')
        return {'event': self.event, 'sample_period': EVENT_PERIODS[self.event],
                'command': self.command, 'enabled_monotonic_ns': self.enabled_ns,
                'disabled_monotonic_ns': self.disabled_ns,
                'duration_seconds': (self.disabled_ns - self.enabled_ns) / 1e9,
                'scope': 'Instrumented run; CPU-wide flat instruction-pointer event samples. '
                         'Report unresolved and kernel samples. PMU skid limits causal cache-miss attribution. '
                         'No exact per-call cost or uninstrumented throughput claim.'}
