"""spycoach overlay: annotated video for a POV clip that has a demo (the demo is the ground truth; nothing is read from pixels).
Alignment: clip file name -> demo, refined by correlating the recorded view yaw rate with the video's horizontal image motion; the same regression gives px per degree, hence the horizontal FOV.
Drawn on the video (world -> screen projection with the calibrated FOV):
 * ring at the opponent's DISPLAYED position (what your screen shows, ~0.1 s old) and a second marker at where he really is now (server state), so you can see how stale the picture is;
 * where he is going: his predicted ground path for the next 0.7 s with a 10-90 % fan, from the learned opponent model while you keep your current keys (A forced to hold keys);
 * strike rule on the TRUE state: 'OPENING' when a swing now would backstab (him rewound by your ping+0.1 s), plus the same rule on what you see;
 * advantage bar (learned two-sided value, true state and as-you-see-it) and a risk bar (P he backstabs you within 1 s), exposure warning when your back is open to him in range;
 * radar (view-up). No manoeuvre advice: the simulator shows no reliable per-moment manoeuvre signal (findings/DEMO/D_value_and_advice.md)."""
import json, os, subprocess
import numpy as np, pandas as pd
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


def font(sz):
    if sz not in FONTS:
        for fp in ('/usr/share/fonts/TTF/DejaVuSans.ttf', '/usr/share/fonts/dejavu/DejaVuSans.ttf', '/usr/share/fonts/noto/NotoSans-Regular.ttf'):
            if os.path.exists(fp):
                FONTS[sz] = ImageFont.truetype(fp, sz); break
        else:
            FONTS[sz] = ImageFont.load_default(size=sz)
    return FONTS[sz]


def cmd_yaw_series(d):
    u = d.uc
    t = u['tick'].astype(float); y = u['yaw']
    keep = np.r_[True, np.diff(t) > 0]
    return t[keep] * TICK, np.unwrap(np.radians(y[keep]))


def align(sig, fps, d, approx_start, search=25.0):
    tt, yaw = cmd_yaw_series(d)
    n = len(sig)
    k = np.arange(-int(search * fps), int(search * fps) + n)
    tq = approx_start + k / fps
    yq = np.interp(tq, tt, yaw)
    rate = np.gradient(yq) * (180 / np.pi)                     # deg per frame
    x = (sig - sig.mean()) / (sig.std() + 1e-9)
    c = fftconvolve(rate, x[::-1], mode='valid')                # sum rate[k+j]*x[j]
    cs = np.cumsum(np.r_[0, rate]); cs2 = np.cumsum(np.r_[0, rate ** 2])
    m = (cs[n:] - cs[:-n]) / n; v = (cs2[n:] - cs2[:-n]) / n - m ** 2
    corr = (c / n) / np.sqrt(np.maximum(v, 1e-12))
    i = int(np.argmax(np.abs(corr)))
    start = approx_start + (k[0] + i) / fps
    seg = rate[i:i + n]
    # px per degree: robust median ratio over frames with a moderate turn rate (phase correlation saturates on fast turns; near-zero rates are noise)
    m = (np.abs(seg) > 0.4) & (np.abs(seg) < 6.0) & (np.abs(sig) < 40)
    slope = float(np.median(np.abs(sig[m] / seg[m]))) if m.sum() > 20 else float(abs(np.dot(seg - seg.mean(), sig - sig.mean()) / (np.dot(seg - seg.mean(), seg - seg.mean()) + 1e-9)))
    return start, float(corr[i]), slope


class Cam:
    def __init__(self, W, H, hfov_deg):
        self.W, self.H = W, H
        self.f = (W / 2) / np.tan(np.radians(hfov_deg) / 2)

    def project(self, P, eye, yaw_deg, pitch_deg):
        y = np.radians(yaw_deg); p = np.radians(pitch_deg)
        fwd = np.array([np.cos(p) * np.cos(y), np.cos(p) * np.sin(y), -np.sin(p)])
        right = np.array([np.sin(y), -np.cos(y), 0.0])
        up = np.array([np.sin(p) * np.cos(y), np.sin(p) * np.sin(y), np.cos(p)])
        v = np.asarray(P, float) - eye
        z = float(v @ fwd)
        if z < 12:
            return None
        return (self.W / 2 + self.f * float(v @ right) / z, self.H / 2 - self.f * float(v @ up) / z)


def build_series(d, t0, t1, a_ent, cands, models):
    """value-model series per candidate enemy on a 4-tick grid"""
    g0 = int(t0) - 80
    A = d.exact_track(a_ent, g0, int(t1) + 80, BLOCK)
    out = {}
    for e in cands:
        B = d.exact_track(e, g0, int(t1) + 80, BLOCK)
        kA = decode_blocks(A['x'], A['y'], A['yaw'], 320.0)[0]; kB = decode_blocks(B['x'], B['y'], B['yaw'], 320.0)[0]
        ksA = np.array([COMBOS[b][1] if b >= 0 else np.nan for b in kA] + [np.nan]); ksB = np.array([COMBOS[b][1] if b >= 0 else np.nan for b in kB] + [np.nan])
        idx = np.arange(12, len(A['x']))
        ok = np.isfinite(A['x'][idx]) & np.isfinite(B['x'][idx]) & np.isfinite(A['x'][idx - 2]) & np.isfinite(B['x'][idx - 2]) & np.isfinite(B['x'][idx - 5]) & np.isfinite(B['x'][idx - 7]) & np.isfinite(A['yaw'][idx]) & np.isfinite(B['yaw'][idx]) & np.isfinite(B['yaw'][idx - 5])
        idx = idx[ok]
        if len(idx) == 0:
            continue
        XT = state_feats(A, B, ksA, ksB, idx, idx); XO = state_feats(A, B, ksA, ksB, idx, idx - 5)
        M = models['models']
        out[e] = dict(tick=A['tick'][idx], VT=M[('XT', 'A_stabs')].predict_proba(XT)[:, 1] - M[('XT', 'B_stabs')].predict_proba(XT)[:, 1],
                      VO=M[('XO', 'A_stabs')].predict_proba(XO)[:, 1] - M[('XO', 'B_stabs')].predict_proba(XO)[:, 1], risk=M[('XT', 'B_stabs')].predict_proba(XT)[:, 1],
                      marginB=XT[:, 5], marginA=XT[:, 4])
    return out


def predict_path(d, a_ent, b_ent, T, polA, polB, rng, nbt=12, N=48):
    """B's predicted ground path from server-now tick T while A holds its current keys. returns dict with percentile paths (nbt+1, 2) and facing"""
    t_lo = int(T) - 80; t_hi = int(T) + 8 * BLOCK
    A = d.exact_track(a_ent, t_lo, t_hi, BLOCK); B = d.exact_track(b_ent, t_lo, t_hi, BLOCK)
    g0 = int(round((T - t_lo) / BLOCK))
    from demo.opp_eval import keys_for
    kfA, ksA = keys_for(A, 320.0); kfB, ksB = keys_for(B, 320.0)
    hb = np.arange(g0 - 5, g0 + 1)
    need = [B['x'][hb], A['x'][hb], kfB[g0 - 3:g0], ksB[g0 - 5:g0], kfA[g0 - 3:g0], ksA[g0 - 5:g0]]
    if g0 < 8 or not all(np.isfinite(x).all() for x in need):
        return None
    ab = np.arange(g0 - 5, g0 + nbt + 1); ab = np.clip(ab, 0, len(A['x']) - 1)
    ping = float(A['ping'][g0]) if np.isfinite(A['ping'][g0]) else 40.0
    S = dict(Bh_x=B['x'][hb][None], Bh_y=B['y'][hb][None], Bh_yaw=B['yaw'][hb][None], Bh_kf=np.r_[kfB[g0 - 5:g0], 0.0][None], Bh_ks=np.r_[ksB[g0 - 5:g0], 0.0][None], Bz=np.array([B['z'][g0]]), M_B=np.array([320.0]), cls_B=np.array([8.0]), ping_B=np.array([B['ping'][g0]]),
             v0_B=(np.array([B['x'][g0] - B['x'][g0 - 1], B['y'][g0] - B['y'][g0 - 1]]) / (BLOCK * TICK))[None],
             A_x=A['x'][ab][None], A_y=A['y'][ab][None], A_yaw=A['yaw'][ab][None], Az=np.array([A['z'][g0]]), M_A=np.array([320.0]), cls_A=np.array([8.0]), ping_A=np.array([ping]),
             Ah_kf=np.r_[kfA[g0 - 5:g0], 0.0][None], Ah_ks=np.r_[ksA[g0 - 5:g0], 0.0][None], v0_A=(np.array([A['x'][g0] - A['x'][g0 - 1], A['y'][g0] - A['y'][g0 - 1]]) / (BLOCK * TICK))[None])
    fz = dict(k=np.zeros(1, int), n=np.full(1, nbt), f=np.array([kfA[g0 - 1]]), s=np.array([ksA[g0 - 1]]))
    o = simulate(S, N, rng, polB, polA=polA, a_mode='sim', a_forced=fz, nb_total=nbt, resolve=False)
    pb = o['posB'][0]; yb = o['yawB'][0]; PRE = o['PRE']
    ticks = np.arange(0, nbt * BLOCK + 1, BLOCK) + PRE
    P = pb[:, ticks]                                          # (N, nbt+1, 2)
    med = np.mean(P, 0)
    med[1:-1] = (med[:-2] + med[1:-1] * 2 + med[2:]) / 4          # light smoothing of the mean path
    med = med[:9]
    return dict(med=med, lo=np.percentile(P, 10, 0)[:9], hi=np.percentile(P, 90, 0)[:9], yaw=yb[:, ticks][:, -1], zB=float(B['z'][g0]), T=T, now=np.array([B['x'][g0], B['y'][g0]]))


def fan_polygon(cam, eye, yaw, pitch, path, z):
    pts_l = []; pts_r = []
    for k in range(len(path['med'])):
        m = path['med'][k]; l = path['lo'][k]; h = path['hi'][k]
        d = h - l
        pm = cam.project((m[0], m[1], z), eye, yaw, pitch)
        if pm is None:
            continue
        pts_l.append(pm)
    return pts_l


def run(clip, demo=None, out=None, offset_s=None, hfov=None):
    W, H, fps, dur = probe(clip)
    stem, end_s = (demo, None) if demo else find_demo(clip)
    if end_s is None:
        end_s = (offset_s or 0.0) + dur
    ensure_dump(stem)
    d = FullDemo(stem)
    approx = end_s - dur
    print('demo', stem, 'clip', round(dur, 1), 's; recording player', d.meta['nick'], flush=True)
    sig, vfps = flow_signal(clip)
    start, corr, slope = align(sig, vfps, d, approx)
    ok = abs(corr) > 0.35
    if hfov is None:
        ratio = (192 / 2) * (np.pi / 180) / max(slope, 1e-6)
        hfov = float(np.degrees(2 * np.arctan(ratio))) if ok and 0.3 < ratio < 3 else 90.0
    print(f'aligned start {start:.2f}s (approx {approx:.2f}, shift {start-approx:+.2f}), corr {corr:+.2f}, calibrated horizontal FOV {hfov:.1f} deg ({slope:.2f} px/deg at 192 px)', flush=True)
    cam = Cam(W, H, hfov)
    t0 = int(start / TICK); t1 = int((start + dur) / TICK)
    pov = d.pov_ent
    # candidate enemies: any opposing player within 450 u at some point of the clip (entity track at 4-tick grid)
    A4 = d.exact_track(pov, t0 - 80, t1 + 80, BLOCK)
    cands = []
    for e in d._idx:
        if e == pov:
            continue
        B4 = d.exact_track(e, t0 - 80, t1 + 80, BLOCK)
        ok2 = np.isfinite(B4['x']) & np.isfinite(A4['x']) & (B4['team'] != A4['team']) & (B4['cls'] == 8)
        if ok2.any() and (np.hypot(B4['x'] - A4['x'], B4['y'] - A4['y'])[ok2] < 450).any():
            cands.append(e)
    print('spy opponents near you in this clip:', len(cands), flush=True)
    series = build_series(d, t0, t1, pov, cands, value_models()) if cands else {}
    tracks1 = {e: d.exact_track(e, t0 - 40, t1 + 40, 1) for e in cands}
    A1 = d.exact_track(pov, t0 - 40, t1 + 40, 1)
    tcs, yaws = cmd_yaw_series(d)
    u = d.uc; ut = u['tick'].astype(float); pitch_c = u['pitch']
    polA = Policy('pov', 0.3); polB = Policy('generic', 0.3); rng = np.random.default_rng(0)
    out = out or os.path.join(OUT, os.path.splitext(os.path.basename(clip))[0].replace(' ', '_') + '_coach.mp4')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    dec = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', clip, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE)
    enc = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', f'{vfps}', '-i', '-', '-i', clip, '-map', '0:v', '-map', '1:a?',
                            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-c:a', 'aac', '-shortest', out], stdin=subprocess.PIPE)
    n = 0; last_pred = {}
    pred_every = max(1, int(round(vfps * 0.12)))
    while True:
        buf = dec.stdout.read(W * H * 3)
        if len(buf) < W * H * 3:
            break
        t = start + n / vfps
        T = t / TICK
        img = Image.frombuffer('RGB', (W, H), buf, 'raw', 'RGB', 0, 1).copy()
        dr = ImageDraw.Draw(img, 'RGBA')
        # camera
        def a_at(tick, key):
            i = int(round(tick)) - (t0 - 40)
            return A1[key][int(np.clip(i, 0, len(A1[key]) - 1))]
        k = int(np.clip(np.searchsorted(ut, T), 0, len(ut) - 1))
        cam_yaw = float(np.degrees(np.interp(T * TICK, tcs, yaws)) % 360); cam_pitch = float(pitch_c[k])
        eye = np.array([a_at(T + 4, 'x'), a_at(T + 4, 'y'), a_at(T + 4, 'z') + EYE])
        # nearest candidate (true state)
        best = None
        for e in cands:
            i = int(round(T)) - (t0 - 40)
            tr = tracks1[e]
            if 0 <= i < len(tr['x']) and np.isfinite(tr['x'][i]) and tr['hp'][i] > 0:
                rg = float(np.hypot(tr['x'][i] - a_at(T, 'x'), tr['y'][i] - a_at(T, 'y')))
                if rg < 450 and (best is None or rg < best[0]):
                    best = (rg, e)
        if best is not None and ok:
            rg, e = best
            tr = tracks1[e]
            i = int(round(T)) - (t0 - 40)
            pa = np.array([a_at(T, 'x'), a_at(T, 'y')]); ya = a_at(T, 'yaw')
            pb_now = np.array([tr['x'][i], tr['y'][i]]); yb_now = tr['yaw'][i]
            ping = float(a_at(T, 'ping')) if np.isfinite(a_at(T, 'ping')) else 40.0
            rew = int(round((ping / 1000 + LERP) / TICK))
            ir = int(np.clip(i - rew, 0, len(tr['x']) - 1)); pb_rew = np.array([tr['x'][ir], tr['y'][ir]])
            walls = np.full((1, 1, 4), 1e9); walls[..., 2:4] = 1e9 + 1
            def opening(pa_, ya_, pb_, yb_):
                h = core.hit_check(pa_[None], np.radians(np.array([ya_])), pb_[None], walls)
                c1, c2, c3, _ = core.angle_checks(pa_[None], np.radians(np.array([ya_])), pb_[None], np.radians(np.array([yb_])))
                return bool(h[0] and c1[0] and c2[0] and c3[0])
            open_true = opening(pa, ya, pb_rew, yb_now)
            # displayed opponent (interpolation delay ~0.1 s) and where he really is
            idp = int(np.clip(i - 7, 0, len(tr['x']) - 1))
            disp = (tr['x'][idp], tr['y'][idp], tr['z'][idp]); now = (tr['x'][i], tr['y'][i], tr['z'][i])
            s_disp = cam.project(disp, eye, cam_yaw, cam_pitch); s_now = cam.project(now, eye, cam_yaw, cam_pitch)
            if s_disp is not None:
                x, y = s_disp; r = max(8, cam.f * 24 / max(rg, 40))
                dr.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255, 220), width=3)
            if s_now is not None:
                x, y = s_now; r = max(6, cam.f * 18 / max(rg, 40))
                dr.ellipse((x - r, y - r, x + r, y + r), outline=(255, 120, 0, 230), width=3)
            # prediction (refresh every ~0.12 s)
            if n % pred_every == 0:
                try:
                    last_pred[e] = predict_path(d, pov, e, T, polA, polB, rng)
                except Exception:
                    last_pred[e] = None
            pp = last_pred.get(e)
            if pp is not None:
                pts = []
                for kk in range(len(pp['med'])):
                    sp = cam.project((pp['med'][kk][0], pp['med'][kk][1], pp['zB'] + 3), eye, cam_yaw, cam_pitch)
                    if sp is not None:
                        pts.append(sp)
                if len(pts) >= 2:
                    dr.line(pts, fill=(255, 120, 0, 235), width=5)
                    # arrow head
                    (x1, y1), (x2, y2) = pts[-2], pts[-1]; ang = np.arctan2(y2 - y1, x2 - x1)
                    dr.polygon([(x2, y2), (x2 - 18 * np.cos(ang - .4), y2 - 18 * np.sin(ang - .4)), (x2 - 18 * np.cos(ang + .4), y2 - 18 * np.sin(ang + .4))], fill=(255, 120, 0, 235))
                    # fan at the end of the path
                    fl = cam.project((pp['lo'][-1][0], pp['lo'][-1][1], pp['zB'] + 3), eye, cam_yaw, cam_pitch); fh = cam.project((pp['hi'][-1][0], pp['hi'][-1][1], pp['zB'] + 3), eye, cam_yaw, cam_pitch)
                    if fl is not None and fh is not None:
                        dr.line([fl, fh], fill=(255, 120, 0, 150), width=3)
            # series values
            sv = series.get(e)
            VT = VO = risk = mB = None
            if sv is not None:
                j = int(np.clip(np.searchsorted(sv['tick'], T), 0, len(sv['tick']) - 1))
                if abs(sv['tick'][j] - T) < 12:
                    VT, VO, risk, mB = sv['VT'][j], sv['VO'][j], sv['risk'][j], sv['marginB'][j]
            # HUD
            dr.rectangle((20, 20, 560, 250), fill=(0, 0, 0, 150))
            dr.text((32, 28), f'range {rg:.0f} u   (swing window 40–90)', font=font(24), fill=(255, 255, 255, 255))
            band = (45 <= rg <= 95)
            dr.rectangle((32, 62, 32 + 220, 74), fill=(60, 60, 60, 220)); bx0 = 32 + np.clip((rg - 20) / 200, 0, 1) * 220
            dr.rectangle((32 + (45 - 20) / 200 * 220, 62, 32 + (95 - 20) / 200 * 220, 74), fill=(40, 160, 70, 220)); dr.rectangle((bx0 - 3, 58, bx0 + 3, 78), fill=(255, 255, 255, 255))
            if VT is not None:
                for yy, lab, val, col in ((90, 'advantage (true)', VT, (80, 160, 255)), (120, 'advantage (seen)', VO, (150, 200, 255))):
                    dr.text((32, yy), f'{lab} {100 * val:+.1f}', font=font(20), fill=(255, 255, 255, 255))
                    cx = 450; w = np.clip(val * 100 / 6, -1, 1) * 90
                    dr.rectangle((cx - 90, yy + 5, cx + 90, yy + 17), fill=(60, 60, 60, 220)); dr.rectangle((min(cx, cx + w), yy + 5, max(cx, cx + w), yy + 17), fill=col + (230,)); dr.rectangle((cx - 1, yy + 2, cx + 1, yy + 20), fill=(255, 255, 255, 255))
                dr.text((32, 152), f'risk: P(he stabs you within 1 s) = {100 * risk:.0f}%', font=font(20), fill=(255, 130, 130, 255) if risk > 0.08 else (255, 255, 255, 255))
            dr.text((32, 182), 'STRIKE RULE: ', font=font(22), fill=(255, 255, 255, 255))
            dr.text((200, 182), 'OPENING NOW' if open_true else 'closed', font=font(22), fill=(80, 255, 120, 255) if open_true else (180, 180, 180, 255))
            if mB is not None and mB > 0 and rg < 130:
                dr.text((32, 212), 'YOUR BACK IS OPEN TO HIM', font=font(24), fill=(255, 90, 60, 255))
            if open_true:
                dr.rectangle((0, 0, W - 1, H - 1), outline=(80, 255, 120, 200), width=8)
            # radar
            R = 130; cx, cy = 170, H - 180; sc = R / 300.0
            dr.ellipse((cx - R, cy - R, cx + R, cy + R), fill=(15, 15, 15, 170))
            rot = np.pi / 2 - np.radians(cam_yaw)
            rel = pb_now - pa; rel = np.array([rel[0] * np.cos(rot) - rel[1] * np.sin(rot), rel[0] * np.sin(rot) + rel[1] * np.cos(rot)])
            px_, py_ = cx + rel[0] * sc, cy - rel[1] * sc
            yb_r = np.radians(yb_now) + rot
            pts = [(px_, py_)] + [(px_ + 120 * np.cos(q), py_ - 120 * np.sin(q)) for q in np.linspace(yb_r + np.pi / 2, yb_r + 3 * np.pi / 2, 20)]
            dr.polygon(pts, fill=(0, 170, 0, 80))
            r90 = 90 * sc; dr.ellipse((cx - r90, cy - r90, cx + r90, cy + r90), outline=(255, 200, 0, 255), width=2)
            dr.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=(255, 255, 255, 255)); dr.line((cx, cy, cx, cy - 40), fill=(255, 255, 255, 255), width=3)
            dr.ellipse((px_ - 7, py_ - 7, px_ + 7, py_ + 7), fill=(255, 80, 60, 255)); dr.line((px_, py_, px_ + 34 * np.cos(yb_r), py_ - 34 * np.sin(yb_r)), fill=(255, 80, 60, 255), width=4)
            if pp is not None:
                path_pts = []
                for kk in range(len(pp['med'])):
                    r_ = pp['med'][kk] - pa; r_ = np.array([r_[0] * np.cos(rot) - r_[1] * np.sin(rot), r_[0] * np.sin(rot) + r_[1] * np.cos(rot)]); path_pts.append((cx + r_[0] * sc, cy - r_[1] * sc))
                if len(path_pts) > 1:
                    dr.line(path_pts, fill=(255, 140, 0, 240), width=3)
            dr.text((cx - R, cy + R + 4), 'radar: you (white, view up) · him (red) · green = his back half-plane · orange = predicted path', font=font(14), fill=(220, 220, 220, 255))
        dr.text((32, H - 34), f'demo t={t:6.2f}s  {"aligned" if ok else "LOW-CONFIDENCE ALIGNMENT: overlay hidden"}  ·  FOV {hfov:.0f}°  ·  white ring = where your screen shows him, orange ring = where he is now', font=font(18), fill=(210, 210, 210, 255))
        enc.stdin.write(img.tobytes()); n += 1
    dec.stdout.close(); enc.stdin.close(); enc.wait(); dec.wait()
    return out
