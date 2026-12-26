"""Shared cue timings, relative to the spoken lines of the replay sequence."""

from bisect import bisect_right

INSERT = (2.26, 2.76, 3.26, 3.76)
READ = (5.32, 6.16, 7.18, 7.64)
SNAPSHOT = 9.87
RESUME = (11.38, 11.66)


def position(p):
    if p < 9:
        return bisect_right(READ, p)
    if p < 9.62:
        return 4
    return 2 + bisect_right(RESUME, p)


def sounds(voice, clicks, frames):
    # One video frame contains exactly 1,000 audio samples at 24 kHz.
    for p in (*INSERT, *READ, SNAPSHOT, *RESUME):
        cue = int(p)
        start = int((sum(frames[:cue]) + (p - cue) * frames[cue]) * 1000)
        clip = clicks[115200:121200] if p in INSERT else clicks[16920:22520]
        strength = 0.12 if p == SNAPSHOT else 0.072
        voice[start : start + len(clip)] += clip * strength / abs(clip).max()


# Additional Bob poses between base samples for the faster motions.
FAST = [
    (120, 227),
    (261, 284),
    (294, 320),
    (356, 371),
    (414, 433),
    (444, 459),
    (536, 582),
    (670, 701),
]
MID = {n: j for j, n in enumerate(n for a, b in FAST for n in range(a, b))}
