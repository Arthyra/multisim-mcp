"""Measurements of native transient results, independent of UI redraw speed."""
from array import array
from bisect import bisect_right
from io import BytesIO
from math import isfinite, sqrt
from pathlib import Path
import sys
import wave


def vector(plot, name, start=0.0, stop=None):
    if plot['digital'] or plot['complex'] or plot['variables'][0]['kind'] != 'time':
        raise ValueError('Select a real transient plot')
    matches = [v['index'] for v in plot['variables'][1:] if name.casefold() in
               (v['name'].casefold(), v['native_name'].casefold())]
    if len(matches) != 1:
        raise ValueError(f'Select one unambiguous vector: {name}')
    col, = matches
    times, values = [], []
    for row in plot['rows']:
        if row[0] < start or (stop is not None and row[0] > stop):
            continue
        if times and row[0] < times[-1]:
            raise ValueError('Transient time moved backwards')
        if times and row[0] == times[-1]:
            values[-1] = row[col]
        else:
            times.append(row[0])
            values.append(row[col])
    if len(times) < 2:
        raise ValueError('Insufficient transient samples')
    return times, values


def edges(times, values, threshold):
    for a, b, u, v in zip(times, times[1:], values, values[1:]):
        if (u < threshold) != (v < threshold):
            yield a + (b-a)*(threshold-u)/(v-u), int(v >= threshold)


def measure(times, values, threshold=None):
    low, high = min(values), max(values)
    if high-low <= max(1e-12, max(abs(high), abs(low))*1e-12):
        raise ValueError('No resolved AC signal above numerical noise')
    level = (low + high) / 2 if threshold is None else threshold
    transitions = list(edges(times, values, level))
    rising = [t for t, bit in transitions if bit]
    if len(rising) < 2:
        raise ValueError('Need two rising crossings. Check threshold, node and observation interval.')
    cycles = len(rising) - 1
    period = (rising[-1] - rising[0]) / cycles
    falling = [t for t, bit in transitions if not bit and rising[0] < t < rising[-1]]
    if len(falling) != cycles or period <= 0:
        raise ValueError('Unresolved switching edges')
    width = sum(f-r for f, r in zip(falling, rising)) / cycles
    return dict(period_s=period, frequency_hz=1/period, high_s=width, low_s=period-width,
                duty_percent=100*width/period, peak_to_peak=high-low, threshold=level,
                cycles=cycles, first_rise_s=rising[0], last_rise_s=rising[-1])


def raw_trace(plot, signals, threshold, start, step, count, expected):
    if not signals or len(set(signals)) != len(signals) or not 1 <= count <= 10000:
        raise ValueError('Use unique signals and 1..10000 samples')
    if not all(map(isfinite, (start, step, threshold))) or step <= 0 or start < 0:
        raise ValueError('Invalid sample grid')
    if expected is not None and (not expected or any(len(s) != len(signals) or set(s)-set('01')
                                                     for s in expected)):
        raise ValueError('Use one bit per signal in each expected state')
    grid = [start+i*step for i in range(count)]
    bits, events = ['']*count, {}
    for signal in signals:
        times, values = vector(plot, signal)
        if grid[0] < times[0] or grid[-1] > times[-1] + 1e-14:
            raise ValueError('Sample grid extends beyond the recorded waveform')
        changes = list(edges(times, values, threshold))
        stamps = [t for t, _ in changes]
        for i, t in enumerate(grid):
            k = bisect_right(stamps, t)
            bits[i] += str(changes[k-1][1] if k else int(values[0] >= threshold))
        events[signal] = dict(count=len(changes), first_edges=changes[:200])
    mismatches = [dict(sample=i+1, time_s=t, expected=expected[i % len(expected)], actual=state)
                  for i, (t, state) in enumerate(zip(grid, bits)) if expected and state != expected[i % len(expected)]]
    return dict(signals=signals, times_s=grid, states=bits, edges=events, mismatches=mismatches,
                passed=not mismatches if expected else None)


def render_audio(times, values, sample_rate, output_path=None, play=False):
    if not 8000 <= sample_rate <= 96000 or times[-1]-times[0] > 30:
        raise ValueError('Use 8–96 kHz and at most 30 seconds')
    samples = []
    j = 0
    for i in range(int((times[-1]-times[0])*sample_rate)):
        t = times[0] + i/sample_rate
        while j+1 < len(times)-1 and times[j+1] < t:
            j += 1
        alpha = (t-times[j])/(times[j+1]-times[j])
        samples.append(values[j] + alpha*(values[j+1]-values[j]))
    if len(samples) < 2:
        raise ValueError('Insufficient recording duration')
    dc = sum(samples)/len(samples)
    peak = max(abs(s-dc) for s in samples)
    rms = sqrt(sum((s-dc)**2 for s in samples)/len(samples))
    gain = 4000/max(peak, 1e-6) if rms > 1e-6 else 0
    pcm = array('h', (round((s-dc)*gain) for s in samples))
    if sys.byteorder != 'little':
        pcm.byteswap()
    buffer = BytesIO()
    with wave.open(buffer, 'wb') as stream:
        stream.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
        stream.writeframes(pcm.tobytes())
    if output_path:
        path = Path(output_path)
        if not path.is_absolute() or path.suffix.lower() != '.wav':
            raise ValueError('Use a new absolute .wav path')
        with path.open('xb') as file:
            file.write(buffer.getvalue())
    if play:
        import winsound
        winsound.PlaySound(buffer.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    return dict(source='transient waveform, not XLV1 buffer', samples=len(samples), sample_rate=sample_rate,
                rms_ac=rms, silent=gain == 0, path=output_path, playback_requested=play,
                max_input_step_s=max(b-a for a,b in zip(times,times[1:])))
