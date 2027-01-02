#!/usr/bin/env python3
"""The packing rule against the driver's own loop, and the estimator on a trial with a known mix."""
import unittest

import score_descriptor_blocks as blocks
import score_descriptor_sizes as score


def driver(size, frames=64):
    """mlx5e_xdp_mpwqe_add_dseg and mlx5e_xdp_mpwqe_is_full for one poll: frames per descriptor, in order."""
    packed, segments, count = [], 2, 0
    for _ in range(frames):
        segments += -(-(4 + size - 4) // 16)      # inline header of 4 bytes, frame without its 4-byte FCS
        count += 1
        if segments + 16 > 15 * 4:
            packed.append(count)
            segments, count = 2, 0
    return packed + ([count] if count else [])


class Packing(unittest.TestCase):
    def test_rule_follows_the_driver_loop(self):
        for size in range(64, 257):
            self.assertEqual(score.packed(size), driver(size)[0], size)
            self.assertAlmostEqual(score.frames_per_descriptor(size), 64 / len(driver(size)), msg=size)

    def test_steps(self):
        self.assertEqual([score.packed(size) for size in (128, 144, 160, 176, 224, 232, 256)], [6, 5, 5, 4, 4, 3, 3])

    def test_estimator_removes_the_time_before_copying(self):
        # 2 s in place at 4 Mpps, 32 frames per descriptor, then 8 s of copying at 2 Mpps, 4 per descriptor
        row = {'xmit': 24_000_000, 'inlnw': 16_000_000, 'mpwqe': 250_000 + 4_000_000}
        result = score.copying(row, 4.0)
        self.assertAlmostEqual(result['rate_mpps'], 2)
        self.assertAlmostEqual(result['frames'], 4)
        self.assertAlmostEqual(result['descriptors_mps'], .5)


class Blocks(unittest.TestCase):
    def test_a_full_descriptor_has_12_to_15_blocks(self):
        found = {size: blocks.blocks(size) for size in range(64, 257)}
        self.assertEqual(set(found.values()), {12, 13, 14, 15})
        self.assertEqual([size for size in (128, 160, 176, 192, 208, 224, 232, 240, 256) if found[size] == 12], [176, 232, 240])

    def test_a_larger_frame_can_be_faster(self):
        self.assertGreater(blocks.predicted(136), blocks.predicted(120))

    def test_longer_trials(self):
        row = {'xmit': 24_000_000, 'inlnw': 16_000_000, 'mpwqe': 4_250_000, 'seconds': '10'}
        longer = {'xmit': 56_000_000, 'inlnw': 48_000_000, 'mpwqe': 12_250_000, 'seconds': '26'}
        self.assertAlmostEqual(score.copying(row, 4.0)['rate_mpps'], score.copying(longer, 4.0)['rate_mpps'])


if __name__ == '__main__':
    unittest.main()
