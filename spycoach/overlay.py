"""spycoach overlay: annotated video for a POV clip that has a demo (the demo is the ground truth; nothing is read
from pixels).

Alignment: clip file name -> demo, refined by correlating the recorded view yaw rate with the video's horizontal
image motion; the same regression gives px per degree, hence the horizontal FOV.

Drawn on the video (world -> screen projection with the calibrated FOV):
 * ring at the opponent's DISPLAYED position (what your screen shows, ~0.1 s old) and a second marker at where he
   really is now (server state), so you can see how stale the picture is;
 * where he is going: his predicted ground path for the next 0.7 s with a 10-90 % fan, from the learned opponent
   model while you keep your current keys (A forced to hold keys);
 * strike rule on the TRUE state: 'OPENING' when a swing now would backstab (him rewound by your ping+0.1 s), plus
   the same rule on what you see;
 * advantage bar (learned two-sided value, true state and as-you-see-it) and a risk bar (P he backstabs you within
   1 s), exposure warning when your back is open to him in range;
 * radar (view-up). No manoeuvre advice: the simulator shows no reliable per-moment manoeuvre signal
   (findings/DEMO/D_value_and_advice.md).
"""

import json
import os
import subprocess

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont
from scipy.signal import fftconvolve
from demo.fulldata import FullDemo, TICK
from demo.decode_keys import BLOCK, decode_blocks, COMBOS
from demo.value_dataset import state_feats
from demo.video_overlay import probe, find_demo, flow_signal
from demo.opp_rollout import Policy
from demo.replay_engine import simulate
from spycore.paths import DATA
from sim import core
from spycoach.common import ensure_dump, value_models

OUT = os.path.join(DATA, 'video')
LERP = 0.1
EYE = 68.0
FONTS = {}


def font(size):
    if size not in FONTS:
        for path in (
            '/usr/share/fonts/TTF/DejaVuSans.ttf',
            '/usr/share/fonts/dejavu/DejaVuSans.ttf',
            '/usr/share/fonts/noto/NotoSans-Regular.ttf',
        ):
            if os.path.exists(path):
                FONTS[size] = ImageFont.truetype(path, size)
                break
        else:
            FONTS[size] = ImageFont.load_default(size=size)
    return FONTS[size]


def cmd_yaw_series(full_demo):
    """the recorder's view yaw from his user commands: (times in s, unwrapped yaw in radians)"""
    usercmds = full_demo.uc
    ticks = usercmds['tick'].astype(float)
    yaw = usercmds['yaw']
    keep = np.r_[True, np.diff(ticks) > 0]
    return ticks[keep] * TICK, np.unwrap(np.radians(yaw[keep]))


def align(flow, fps, full_demo, approx_start, search=25.0):
    """Find the clip's start in the demo: the offset (within +-search s of approx_start) where the recorded yaw rate
    correlates best with the video's horizontal motion. Returns (start s, correlation, px per degree)."""
    cmd_times, cmd_yaw = cmd_yaw_series(full_demo)
    n_frames = len(flow)
    offsets = np.arange(-int(search * fps), int(search * fps) + n_frames)
    query_times = approx_start + offsets / fps
    query_yaw = np.interp(query_times, cmd_times, cmd_yaw)
    # deg per frame
    yaw_rate = np.gradient(query_yaw) * (180 / np.pi)
    flow_norm = (flow - flow.mean()) / (flow.std() + 1e-9)
    # sum rate[k+j]*x[j]
    cross = fftconvolve(yaw_rate, flow_norm[::-1], mode='valid')
    cum_rate = np.cumsum(np.r_[0, yaw_rate])
    cum_rate_sq = np.cumsum(np.r_[0, yaw_rate**2])
    window_mean = (cum_rate[n_frames:] - cum_rate[:-n_frames]) / n_frames
    window_var = (cum_rate_sq[n_frames:] - cum_rate_sq[:-n_frames]) / n_frames - window_mean**2
    corr = (cross / n_frames) / np.sqrt(np.maximum(window_var, 1e-12))
    best = int(np.argmax(np.abs(corr)))
    start = approx_start + (offsets[0] + best) / fps
    seg_rate = yaw_rate[best : best + n_frames]
    # px per degree: robust median ratio over frames with a moderate turn rate
    # (phase correlation saturates on fast turns; near-zero rates are noise)
    moderate = (np.abs(seg_rate) > 0.4) & (np.abs(seg_rate) < 6.0) & (np.abs(flow) < 40)
    slope = (
        float(np.median(np.abs(flow[moderate] / seg_rate[moderate])))
        if moderate.sum() > 20
        else float(
            abs(
                np.dot(seg_rate - seg_rate.mean(), flow - flow.mean())
                / (np.dot(seg_rate - seg_rate.mean(), seg_rate - seg_rate.mean()) + 1e-9)
            )
        )
    )
    return start, float(corr[best]), slope


class Cam:
    """pinhole camera of the recorder's view: world point -> screen pixel"""

    def __init__(self, W, H, hfov_deg):
        self.W, self.H = W, H
        self.f = (W / 2) / np.tan(np.radians(hfov_deg) / 2)

    def project(self, point, eye, yaw_deg, pitch_deg):
        yaw = np.radians(yaw_deg)
        pitch = np.radians(pitch_deg)
        fwd = np.array([np.cos(pitch) * np.cos(yaw), np.cos(pitch) * np.sin(yaw), -np.sin(pitch)])
        right = np.array([np.sin(yaw), -np.cos(yaw), 0.0])
        up = np.array([np.sin(pitch) * np.cos(yaw), np.sin(pitch) * np.sin(yaw), np.cos(pitch)])
        rel = np.asarray(point, float) - eye
        depth = float(rel @ fwd)
        if depth < 12:
            return None
        return (self.W / 2 + self.f * float(rel @ right) / depth, self.H / 2 - self.f * float(rel @ up) / depth)


def build_series(full_demo, t0, t1, a_ent, cands, models):
    """value-model series per candidate enemy on a 4-tick grid"""
    grid_start = int(t0) - 80
    track_a = full_demo.exact_track(a_ent, grid_start, int(t1) + 80, BLOCK)
    out = {}
    for enemy in cands:
        track_b = full_demo.exact_track(enemy, grid_start, int(t1) + 80, BLOCK)
        keys_a = decode_blocks(track_a['x'], track_a['y'], track_a['yaw'], 320.0)[0]
        keys_b = decode_blocks(track_b['x'], track_b['y'], track_b['yaw'], 320.0)[0]
        side_keys_a = np.array([COMBOS[combo][1] if combo >= 0 else np.nan for combo in keys_a] + [np.nan])
        side_keys_b = np.array([COMBOS[combo][1] if combo >= 0 else np.nan for combo in keys_b] + [np.nan])
        idx = np.arange(12, len(track_a['x']))
        valid = (
            np.isfinite(track_a['x'][idx])
            & np.isfinite(track_b['x'][idx])
            & np.isfinite(track_a['x'][idx - 2])
            & np.isfinite(track_b['x'][idx - 2])
            & np.isfinite(track_b['x'][idx - 5])
            & np.isfinite(track_b['x'][idx - 7])
            & np.isfinite(track_a['yaw'][idx])
            & np.isfinite(track_b['yaw'][idx])
            & np.isfinite(track_b['yaw'][idx - 5])
        )
        idx = idx[valid]
        if len(idx) == 0:
            continue
        # features of the true state, and of the state as you see it (him 5 blocks old)
        feats_true = state_feats(track_a, track_b, side_keys_a, side_keys_b, idx, idx)
        feats_seen = state_feats(track_a, track_b, side_keys_a, side_keys_b, idx, idx - 5)
        fitted = models['models']
        out[enemy] = dict(
            tick=track_a['tick'][idx],
            VT=fitted[('XT', 'A_stabs')].predict_proba(feats_true)[:, 1]
            - fitted[('XT', 'B_stabs')].predict_proba(feats_true)[:, 1],
            VO=fitted[('XO', 'A_stabs')].predict_proba(feats_seen)[:, 1]
            - fitted[('XO', 'B_stabs')].predict_proba(feats_seen)[:, 1],
            risk=fitted[('XT', 'B_stabs')].predict_proba(feats_true)[:, 1],
            marginB=feats_true[:, 5],
            marginA=feats_true[:, 4],
        )
    return out


def predict_path(full_demo, a_ent, b_ent, T, polA, polB, rng, nbt=12, N=48):
    """B's predicted ground path from server-now tick T while A holds its current keys.
    returns dict with percentile paths (nbt+1, 2) and facing"""
    t_lo = int(T) - 80
    t_hi = int(T) + 8 * BLOCK
    track_a = full_demo.exact_track(a_ent, t_lo, t_hi, BLOCK)
    track_b = full_demo.exact_track(b_ent, t_lo, t_hi, BLOCK)
    now_block = int(round((T - t_lo) / BLOCK))
    from demo.opp_eval import keys_for

    fwd_keys_a, side_keys_a = keys_for(track_a, 320.0)
    fwd_keys_b, side_keys_b = keys_for(track_b, 320.0)
    history = np.arange(now_block - 5, now_block + 1)
    need = [
        track_b['x'][history],
        track_a['x'][history],
        fwd_keys_b[now_block - 3 : now_block],
        side_keys_b[now_block - 5 : now_block],
        fwd_keys_a[now_block - 3 : now_block],
        side_keys_a[now_block - 5 : now_block],
    ]
    if now_block < 8 or not all(np.isfinite(values).all() for values in need):
        return None
    a_blocks = np.arange(now_block - 5, now_block + nbt + 1)
    a_blocks = np.clip(a_blocks, 0, len(track_a['x']) - 1)
    ping = float(track_a['ping'][now_block]) if np.isfinite(track_a['ping'][now_block]) else 40.0
    start_state = dict(
        Bh_x=track_b['x'][history][None],
        Bh_y=track_b['y'][history][None],
        Bh_yaw=track_b['yaw'][history][None],
        Bh_kf=np.r_[fwd_keys_b[now_block - 5 : now_block], 0.0][None],
        Bh_ks=np.r_[side_keys_b[now_block - 5 : now_block], 0.0][None],
        Bz=np.array([track_b['z'][now_block]]),
        M_B=np.array([320.0]),
        cls_B=np.array([8.0]),
        ping_B=np.array([track_b['ping'][now_block]]),
        v0_B=(
            np.array(
                [
                    track_b['x'][now_block] - track_b['x'][now_block - 1],
                    track_b['y'][now_block] - track_b['y'][now_block - 1],
                ]
            )
            / (BLOCK * TICK)
        )[None],
        A_x=track_a['x'][a_blocks][None],
        A_y=track_a['y'][a_blocks][None],
        A_yaw=track_a['yaw'][a_blocks][None],
        Az=np.array([track_a['z'][now_block]]),
        M_A=np.array([320.0]),
        cls_A=np.array([8.0]),
        ping_A=np.array([ping]),
        Ah_kf=np.r_[fwd_keys_a[now_block - 5 : now_block], 0.0][None],
        Ah_ks=np.r_[side_keys_a[now_block - 5 : now_block], 0.0][None],
        v0_A=(
            np.array(
                [
                    track_a['x'][now_block] - track_a['x'][now_block - 1],
                    track_a['y'][now_block] - track_a['y'][now_block - 1],
                ]
            )
            / (BLOCK * TICK)
        )[None],
    )
    # A keeps the keys of his last block for the whole rollout
    forced_keys = dict(
        k=np.zeros(1, int),
        n=np.full(1, nbt),
        f=np.array([fwd_keys_a[now_block - 1]]),
        s=np.array([side_keys_a[now_block - 1]]),
    )
    rollout = simulate(
        start_state, N, rng, polB, polA=polA, a_mode='sim', a_forced=forced_keys, nb_total=nbt, resolve=False
    )
    pos_b = rollout['posB'][0]
    yaw_b = rollout['yawB'][0]
    pre = rollout['PRE']
    ticks = np.arange(0, nbt * BLOCK + 1, BLOCK) + pre
    # (N, nbt+1, 2)
    paths = pos_b[:, ticks]
    mean_path = np.mean(paths, 0)
    # light smoothing of the mean path
    mean_path[1:-1] = (mean_path[:-2] + mean_path[1:-1] * 2 + mean_path[2:]) / 4
    mean_path = mean_path[:9]
    return dict(
        med=mean_path,
        lo=np.percentile(paths, 10, 0)[:9],
        hi=np.percentile(paths, 90, 0)[:9],
        yaw=yaw_b[:, ticks][:, -1],
        zB=float(track_b['z'][now_block]),
        T=T,
        now=np.array([track_b['x'][now_block], track_b['y'][now_block]]),
    )


def fan_polygon(cam, eye, yaw, pitch, path, z):
    left_pts = []
    right_pts = []
    for k in range(len(path['med'])):
        mid = path['med'][k]
        low = path['lo'][k]
        high = path['hi'][k]
        spread = high - low
        projected = cam.project((mid[0], mid[1], z), eye, yaw, pitch)
        if projected is None:
            continue
        left_pts.append(projected)
    return left_pts


def run(clip, demo=None, out=None, offset_s=None, hfov=None):
    width, height, fps, duration = probe(clip)
    stem, end_s = (demo, None) if demo else find_demo(clip)
    if end_s is None:
        end_s = (offset_s or 0.0) + duration
    ensure_dump(stem)
    full_demo = FullDemo(stem)
    approx_start = end_s - duration
    print('demo', stem, 'clip', round(duration, 1), 's; recording player', full_demo.meta['nick'], flush=True)

    # ---- align the clip with the demo, calibrate the FOV
    flow, video_fps = flow_signal(clip)
    start, corr, slope = align(flow, video_fps, full_demo, approx_start)
    aligned = abs(corr) > 0.35
    if hfov is None:
        ratio = (192 / 2) * (np.pi / 180) / max(slope, 1e-6)
        hfov = float(np.degrees(2 * np.arctan(ratio))) if aligned and 0.3 < ratio < 3 else 90.0
    print(
        f'aligned start {start:.2f}s (approx {approx_start:.2f}, shift {start - approx_start:+.2f}), '
        f'corr {corr:+.2f}, calibrated horizontal FOV {hfov:.1f} deg ({slope:.2f} px/deg at 192 px)',
        flush=True,
    )
    cam = Cam(width, height, hfov)
    tick0 = int(start / TICK)
    tick1 = int((start + duration) / TICK)
    pov = full_demo.pov_ent

    # ---- candidate enemies: any opposing player within 450 u at some point of the clip
    # (entity track at 4-tick grid)
    pov_track4 = full_demo.exact_track(pov, tick0 - 80, tick1 + 80, BLOCK)
    candidates = []
    for enemy in full_demo._idx:
        if enemy == pov:
            continue
        enemy_track4 = full_demo.exact_track(enemy, tick0 - 80, tick1 + 80, BLOCK)
        both_alive_spy = (
            np.isfinite(enemy_track4['x'])
            & np.isfinite(pov_track4['x'])
            & (enemy_track4['team'] != pov_track4['team'])
            & (enemy_track4['cls'] == 8)
        )
        if (
            both_alive_spy.any()
            and (
                np.hypot(enemy_track4['x'] - pov_track4['x'], enemy_track4['y'] - pov_track4['y'])[both_alive_spy] < 450
            ).any()
        ):
            candidates.append(enemy)
    print('spy opponents near you in this clip:', len(candidates), flush=True)
    series = build_series(full_demo, tick0, tick1, pov, candidates, value_models()) if candidates else {}
    enemy_tracks = {enemy: full_demo.exact_track(enemy, tick0 - 40, tick1 + 40, 1) for enemy in candidates}
    pov_track = full_demo.exact_track(pov, tick0 - 40, tick1 + 40, 1)
    cmd_times, cmd_yaws = cmd_yaw_series(full_demo)
    usercmds = full_demo.uc
    cmd_ticks = usercmds['tick'].astype(float)
    cmd_pitch = usercmds['pitch']
    pov_policy = Policy('pov', 0.3)
    enemy_policy = Policy('generic', 0.3)
    rng = np.random.default_rng(0)

    # ---- video in -> annotated video out (ffmpeg pipes, raw RGB frames)
    out = out or os.path.join(OUT, os.path.splitext(os.path.basename(clip))[0].replace(' ', '_') + '_coach.mp4')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    decoder = subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-i', clip, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE
    )
    encoder = subprocess.Popen(
        ['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}',
         '-r', f'{video_fps}', '-i', '-', '-i', clip, '-map', '0:v', '-map', '1:a?',
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-c:a', 'aac', '-shortest', out],
        stdin=subprocess.PIPE,
    )  # fmt: skip
    frame_no = 0
    last_pred = {}
    pred_every = max(1, int(round(video_fps * 0.12)))
    while True:
        frame = decoder.stdout.read(width * height * 3)
        if len(frame) < width * height * 3:
            break
        t = start + frame_no / video_fps
        now_tick = t / TICK
        img = Image.frombuffer('RGB', (width, height), frame, 'raw', 'RGB', 0, 1).copy()
        draw = ImageDraw.Draw(img, 'RGBA')

        # camera
        def pov_at(tick, key):
            index = int(round(tick)) - (tick0 - 40)
            return pov_track[key][int(np.clip(index, 0, len(pov_track[key]) - 1))]

        cmd_index = int(np.clip(np.searchsorted(cmd_ticks, now_tick), 0, len(cmd_ticks) - 1))
        cam_yaw = float(np.degrees(np.interp(now_tick * TICK, cmd_times, cmd_yaws)) % 360)
        cam_pitch = float(cmd_pitch[cmd_index])
        eye = np.array([pov_at(now_tick + 4, 'x'), pov_at(now_tick + 4, 'y'), pov_at(now_tick + 4, 'z') + EYE])

        # nearest candidate (true state)
        best = None
        for enemy in candidates:
            now_index = int(round(now_tick)) - (tick0 - 40)
            track = enemy_tracks[enemy]
            if 0 <= now_index < len(track['x']) and np.isfinite(track['x'][now_index]) and track['hp'][now_index] > 0:
                enemy_range = float(
                    np.hypot(
                        track['x'][now_index] - pov_at(now_tick, 'x'),
                        track['y'][now_index] - pov_at(now_tick, 'y'),
                    )
                )
                if enemy_range < 450 and (best is None or enemy_range < best[0]):
                    best = (enemy_range, enemy)
        if best is not None and aligned:
            enemy_range, enemy = best
            track = enemy_tracks[enemy]
            now_index = int(round(now_tick)) - (tick0 - 40)
            pov_pos = np.array([pov_at(now_tick, 'x'), pov_at(now_tick, 'y')])
            pov_yaw = pov_at(now_tick, 'yaw')
            enemy_pos = np.array([track['x'][now_index], track['y'][now_index]])
            enemy_yaw = track['yaw'][now_index]
            ping = float(pov_at(now_tick, 'ping')) if np.isfinite(pov_at(now_tick, 'ping')) else 40.0
            # the server rewinds him by your ping + interpolation delay when you swing
            rewind = int(round((ping / 1000 + LERP) / TICK))
            rewound_index = int(np.clip(now_index - rewind, 0, len(track['x']) - 1))
            enemy_pos_rewound = np.array([track['x'][rewound_index], track['y'][rewound_index]])
            walls = np.full((1, 1, 4), 1e9)
            walls[..., 2:4] = 1e9 + 1

            def opening(attacker_pos, attacker_yaw, victim_pos, victim_yaw):
                hit = core.hit_check(attacker_pos[None], np.radians(np.array([attacker_yaw])), victim_pos[None], walls)
                check1, check2, check3, _ = core.angle_checks(
                    attacker_pos[None],
                    np.radians(np.array([attacker_yaw])),
                    victim_pos[None],
                    np.radians(np.array([victim_yaw])),
                )
                return bool(hit[0] and check1[0] and check2[0] and check3[0])

            open_true = opening(pov_pos, pov_yaw, enemy_pos_rewound, enemy_yaw)

            # displayed opponent (interpolation delay ~0.1 s) and where he really is
            shown_index = int(np.clip(now_index - 7, 0, len(track['x']) - 1))
            shown_pos = (track['x'][shown_index], track['y'][shown_index], track['z'][shown_index])
            true_pos = (track['x'][now_index], track['y'][now_index], track['z'][now_index])
            screen_shown = cam.project(shown_pos, eye, cam_yaw, cam_pitch)
            screen_true = cam.project(true_pos, eye, cam_yaw, cam_pitch)
            if screen_shown is not None:
                sx, sy = screen_shown
                radius = max(8, cam.f * 24 / max(enemy_range, 40))
                draw.ellipse(
                    (sx - radius, sy - radius, sx + radius, sy + radius), outline=(255, 255, 255, 220), width=3
                )
            if screen_true is not None:
                sx, sy = screen_true
                radius = max(6, cam.f * 18 / max(enemy_range, 40))
                draw.ellipse((sx - radius, sy - radius, sx + radius, sy + radius), outline=(255, 120, 0, 230), width=3)

            # prediction (refresh every ~0.12 s)
            if frame_no % pred_every == 0:
                try:
                    last_pred[enemy] = predict_path(full_demo, pov, enemy, now_tick, pov_policy, enemy_policy, rng)
                except Exception:
                    last_pred[enemy] = None
            pred = last_pred.get(enemy)
            if pred is not None:
                points = []
                for step in range(len(pred['med'])):
                    screen_point = cam.project(
                        (pred['med'][step][0], pred['med'][step][1], pred['zB'] + 3), eye, cam_yaw, cam_pitch
                    )
                    if screen_point is not None:
                        points.append(screen_point)
                if len(points) >= 2:
                    draw.line(points, fill=(255, 120, 0, 235), width=5)
                    # arrow head
                    (x1, y1), (x2, y2) = points[-2], points[-1]
                    heading = np.arctan2(y2 - y1, x2 - x1)
                    draw.polygon(
                        [
                            (x2, y2),
                            (x2 - 18 * np.cos(heading - 0.4), y2 - 18 * np.sin(heading - 0.4)),
                            (x2 - 18 * np.cos(heading + 0.4), y2 - 18 * np.sin(heading + 0.4)),
                        ],
                        fill=(255, 120, 0, 235),
                    )
                    # fan at the end of the path
                    fan_lo = cam.project(
                        (pred['lo'][-1][0], pred['lo'][-1][1], pred['zB'] + 3), eye, cam_yaw, cam_pitch
                    )
                    fan_hi = cam.project(
                        (pred['hi'][-1][0], pred['hi'][-1][1], pred['zB'] + 3), eye, cam_yaw, cam_pitch
                    )
                    if fan_lo is not None and fan_hi is not None:
                        draw.line([fan_lo, fan_hi], fill=(255, 120, 0, 150), width=3)

            # series values
            values = series.get(enemy)
            adv_true = adv_seen = risk = back_margin = None
            if values is not None:
                j = int(np.clip(np.searchsorted(values['tick'], now_tick), 0, len(values['tick']) - 1))
                if abs(values['tick'][j] - now_tick) < 12:
                    adv_true, adv_seen, risk, back_margin = (
                        values['VT'][j],
                        values['VO'][j],
                        values['risk'][j],
                        values['marginB'][j],
                    )

            # HUD
            draw.rectangle((20, 20, 560, 250), fill=(0, 0, 0, 150))
            draw.text(
                (32, 28), f'range {enemy_range:.0f} u   (swing window 40–90)', font=font(24), fill=(255, 255, 255, 255)
            )
            in_band = 45 <= enemy_range <= 95
            draw.rectangle((32, 62, 32 + 220, 74), fill=(60, 60, 60, 220))
            range_x = 32 + np.clip((enemy_range - 20) / 200, 0, 1) * 220
            draw.rectangle((32 + (45 - 20) / 200 * 220, 62, 32 + (95 - 20) / 200 * 220, 74), fill=(40, 160, 70, 220))
            draw.rectangle((range_x - 3, 58, range_x + 3, 78), fill=(255, 255, 255, 255))
            if adv_true is not None:
                for bar_y, label, value, colour in (
                    (90, 'advantage (true)', adv_true, (80, 160, 255)),
                    (120, 'advantage (seen)', adv_seen, (150, 200, 255)),
                ):
                    draw.text((32, bar_y), f'{label} {100 * value:+.1f}', font=font(20), fill=(255, 255, 255, 255))
                    cx = 450
                    bar_w = np.clip(value * 100 / 6, -1, 1) * 90
                    draw.rectangle((cx - 90, bar_y + 5, cx + 90, bar_y + 17), fill=(60, 60, 60, 220))
                    draw.rectangle(
                        (min(cx, cx + bar_w), bar_y + 5, max(cx, cx + bar_w), bar_y + 17), fill=colour + (230,)
                    )
                    draw.rectangle((cx - 1, bar_y + 2, cx + 1, bar_y + 20), fill=(255, 255, 255, 255))
                draw.text(
                    (32, 152),
                    f'risk: P(he stabs you within 1 s) = {100 * risk:.0f}%',
                    font=font(20),
                    fill=(255, 130, 130, 255) if risk > 0.08 else (255, 255, 255, 255),
                )
            draw.text((32, 182), 'STRIKE RULE: ', font=font(22), fill=(255, 255, 255, 255))
            draw.text(
                (200, 182),
                'OPENING NOW' if open_true else 'closed',
                font=font(22),
                fill=(80, 255, 120, 255) if open_true else (180, 180, 180, 255),
            )
            if back_margin is not None and back_margin > 0 and enemy_range < 130:
                draw.text((32, 212), 'YOUR BACK IS OPEN TO HIM', font=font(24), fill=(255, 90, 60, 255))
            if open_true:
                draw.rectangle((0, 0, width - 1, height - 1), outline=(80, 255, 120, 200), width=8)

            # radar
            radar_r = 130
            cx, cy = 170, height - 180
            scale = radar_r / 300.0
            draw.ellipse((cx - radar_r, cy - radar_r, cx + radar_r, cy + radar_r), fill=(15, 15, 15, 170))
            rot = np.pi / 2 - np.radians(cam_yaw)
            rel = enemy_pos - pov_pos
            rel = np.array([rel[0] * np.cos(rot) - rel[1] * np.sin(rot), rel[0] * np.sin(rot) + rel[1] * np.cos(rot)])
            enemy_x, enemy_y = cx + rel[0] * scale, cy - rel[1] * scale
            enemy_heading = np.radians(enemy_yaw) + rot
            # his back half-plane
            points = [(enemy_x, enemy_y)] + [
                (enemy_x + 120 * np.cos(angle), enemy_y - 120 * np.sin(angle))
                for angle in np.linspace(enemy_heading + np.pi / 2, enemy_heading + 3 * np.pi / 2, 20)
            ]
            draw.polygon(points, fill=(0, 170, 0, 80))
            swing_r = 90 * scale
            draw.ellipse((cx - swing_r, cy - swing_r, cx + swing_r, cy + swing_r), outline=(255, 200, 0, 255), width=2)
            draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=(255, 255, 255, 255))
            draw.line((cx, cy, cx, cy - 40), fill=(255, 255, 255, 255), width=3)
            draw.ellipse((enemy_x - 7, enemy_y - 7, enemy_x + 7, enemy_y + 7), fill=(255, 80, 60, 255))
            draw.line(
                (enemy_x, enemy_y, enemy_x + 34 * np.cos(enemy_heading), enemy_y - 34 * np.sin(enemy_heading)),
                fill=(255, 80, 60, 255),
                width=4,
            )
            if pred is not None:
                path_pts = []
                for step in range(len(pred['med'])):
                    offset = pred['med'][step] - pov_pos
                    offset = np.array(
                        [
                            offset[0] * np.cos(rot) - offset[1] * np.sin(rot),
                            offset[0] * np.sin(rot) + offset[1] * np.cos(rot),
                        ]
                    )
                    path_pts.append((cx + offset[0] * scale, cy - offset[1] * scale))
                if len(path_pts) > 1:
                    draw.line(path_pts, fill=(255, 140, 0, 240), width=3)
            draw.text(
                (cx - radar_r, cy + radar_r + 4),
                'radar: you (white, view up) · him (red) · green = his back half-plane · orange = predicted path',
                font=font(14),
                fill=(220, 220, 220, 255),
            )
        draw.text(
            (32, height - 34),
            f'demo t={t:6.2f}s  {"aligned" if aligned else "LOW-CONFIDENCE ALIGNMENT: overlay hidden"}  ·  '
            f'FOV {hfov:.0f}°  ·  white ring = where your screen shows him, orange ring = where he is now',
            font=font(18),
            fill=(210, 210, 210, 255),
        )
        encoder.stdin.write(img.tobytes())
        frame_no += 1
    decoder.stdout.close()
    encoder.stdin.close()
    encoder.wait()
    decoder.wait()
    return out
