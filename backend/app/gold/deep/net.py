"""The network and how it learns. Needs PyTorch, which only the gold-deep image installs (backend/Dockerfile.deep).

    the books  the starting point is what the trading classics agree on (Turtle, Murphy, Schwager): go with the 3, 6 and
               12-month trend. Long studies put that at a yearly Sharpe ratio of about 0.4 in a single market, no more
    reads      the last 5 trading days, hour by hour. Each input group is squeezed to a few numbers, then a recurrent
               layer (GRU) carries the story through the week
    forecasts  what the books miss: a correction for the next day and the next week, and how wide the outcome may be.
               The average gain of simply holding gold is taken out first, so a bull market cannot pass for skill
    mirror     half of its lessons are the market upside down (rises become falls; news and rates hidden, they have no
               mirror image). It can only learn price patterns that work both ways, not "gold always comes back"
    ensemble   five networks from different starts; they answer together, their disagreement is the doubt

It is small on purpose. On 2022-2024, networks twice as large learned the past (forecast and outcome correlated 0.44)
and not the weeks after it (0.02).

From forecast to position (`stance`) is arithmetic, not magic: full size at an expected yearly Sharpe ratio of 1, after
multiplying the books' part and the network's part each by the trust it has earned. Trust follows the record of the
forecasts (`trust_path`): a part whose forecasts do not come true is turned down until it is silent.

Learning on the job (`learn`): a few small steps on the newest days (or on the hours of a trade that just closed) mixed
with three times as many windows from the whole history, and a pull back to the last fully trained weights. The mix is
what stops a network from forgetting ten years because of last Tuesday.
"""
from __future__ import annotations

import copy
import io
from dataclasses import asdict, dataclass, field

import numpy as np
import torch
from torch import nn

from app.gold.deep.features import DAY, HORIZONS, LATE, Data

T_DF = 4.0                              # the forecast's bell curve has fat tails (Student t), as gold does
PER_YEAR = [252 * DAY / h for h in HORIZONS]
BOOK, BOOK_INPUTS = 0.4, ("ret_60d", "ret_120d", "ret_250d")
TRUST0 = np.array([1.0, 0.5])           # before any record: the books' number is already modest; the network has to earn it
TRUST_WEIGHT = 4.0                      # ... give or take one half
MIRRORED = ("price", "dollar")          # the groups that exist in the upside-down market
UNSIGNED = ("vol_fast", "vol_slow")     # ... and the price inputs without a direction


@dataclass(frozen=True)
class Config:
    seq: int = 5 * DAY       # hours it reads
    burn: int = DAY          # of a training window: read but not scored
    width: int = 3           # numbers per input group
    hidden: int = 8
    drop: float = 0.5
    group_drop: float = 0.2
    mirror: float = 0.5
    steps: int = 200
    batch: int = 32
    lr: float = 2e-3
    decay: float = 1e-1
    seeds: int = 5
    learn_lr: float = 2e-4
    learn_steps: int = 6
    anchor: float = 1.0


class GoldNet(nn.Module):
    def __init__(self, sizes: list[int], cfg: Config):
        super().__init__()
        self.cuts = np.cumsum([0, *sizes]).tolist()
        self.enc = nn.ModuleList(nn.Sequential(nn.Dropout(cfg.drop / 2), nn.Linear(n, cfg.width), nn.Tanh()) for n in sizes)
        k = len(sizes) * (cfg.width + 1)
        self.rnn = nn.GRU(k, cfg.hidden, batch_first=True)
        self.skip = nn.Linear(k, cfg.hidden)
        self.norm = nn.LayerNorm(cfg.hidden)
        self.drop = nn.Dropout(cfg.drop)
        self.mid = nn.Linear(cfg.hidden, len(HORIZONS))
        self.width = nn.Linear(cfg.hidden, len(HORIZONS))
        nn.init.normal_(self.mid.weight, std=0.01)     # it starts with no opinion
        nn.init.zeros_(self.mid.bias)

    def forward(self, x: torch.Tensor, m: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        z = [e(x[..., self.cuts[g]:self.cuts[g + 1]]) * m[..., g:g + 1] for g, e in enumerate(self.enc)]
        u = torch.cat([*z, m], -1)
        h, _ = self.rnn(u)
        h = self.drop(self.norm(h + self.skip(u)))
        return self.mid(h), nn.functional.softplus(self.width(h)) + 0.2


@dataclass
class Ensemble:
    cfg: Config
    groups: list[str]
    sizes: list[int]
    nets: list[GoldNet]
    meta: dict = field(default_factory=dict)

    def copy(self) -> "Ensemble":
        return Ensemble(self.cfg, list(self.groups), list(self.sizes), copy.deepcopy(self.nets), dict(self.meta))

    def dump(self) -> bytes:
        f = io.BytesIO()
        torch.save({"cfg": asdict(self.cfg), "groups": self.groups, "sizes": self.sizes, "meta": self.meta,
                    "nets": [n.state_dict() for n in self.nets]}, f)
        return f.getvalue()

    @staticmethod
    def load(raw: bytes) -> "Ensemble":
        d = torch.load(io.BytesIO(raw), weights_only=True)
        cfg, nets = Config(**d["cfg"]), []
        for s in d["nets"]:
            n = GoldNet(d["sizes"], cfg)
            n.load_state_dict(s)
            nets.append(n.eval())
        return Ensemble(cfg, d["groups"], d["sizes"], nets, d["meta"])

    def fits(self, data: Data) -> bool:
        """The stored network reads the same inputs in the same order as this code builds."""
        return self.groups == list(data.groups) and self.sizes == [b - a for a, b in data.groups.values()]


# ------------------------------------------------------------------------------------------------ the lesson
def drift_of(data: Data, end: int) -> float:
    r = data.fwd[:end] / data.vol[:end]
    return float(np.nanmean(r)) if np.isfinite(r).any() else 0.0


def book(data: Data) -> np.ndarray:
    """The yearly Sharpe ratio the books' trend rule expects now, from -BOOK to +BOOK."""
    return BOOK * np.clip(data.X[:, [data.names.index(n) for n in BOOK_INPUTS]], -1, 1).mean(1).astype(float)


def tensors(data: Data, drift: float) -> dict[str, torch.Tensor]:
    signed = [n.startswith(("ret_", "trend_", "range_", "wick_", "eur_")) and n not in UNSIGNED for n in data.names]
    y = data.out - drift * np.sqrt(np.array(HORIZONS))
    return {k: torch.as_tensor(np.asarray(v, np.float32)) for k, v in {
        "x": data.X, "m": data.mask, "y": np.nan_to_num(y - book(data)[:, None] / np.sqrt(PER_YEAR)), "ok": np.isfinite(y), "sign": np.where(signed, -1, 1),
        "keep": [g in MIRRORED for g in data.groups]}.items()} | {"h": torch.tensor([LATE + h for h in HORIZONS])}


def loss_of(net: GoldNet, d: dict[str, torch.Tensor], starts: np.ndarray, end: int, cfg: Config, gen: torch.Generator) -> torch.Tensor:
    """How badly the forecasts of these windows missed. Only outcomes already known before step `end` count."""
    idx = torch.as_tensor(starts)[:, None] + torch.arange(cfg.seq)[None]
    x, m, y = d["x"][idx], d["m"][idx], d["y"][idx]
    m = m * (torch.rand((len(starts), 1, m.shape[-1]), generator=gen) >= cfg.group_drop)
    flip = (torch.rand((len(starts), 1, 1), generator=gen) < cfg.mirror).float()
    x, m, y = x * (1 + flip * (d["sign"] - 1)), m * (1 + flip * (d["keep"] - 1)), y * (1 - 2 * flip)
    mid, width = net(x, m)
    ok = (d["ok"][idx] * (idx[..., None] + d["h"] < end))[:, cfg.burn:]
    z = ((y - mid) / width)[:, cfg.burn:]
    nll = ((T_DF + 1) / 2 * torch.log1p(z * z / T_DF) + torch.log(width[:, cfg.burn:])) * ok
    return nll.sum() / ok.sum().clamp(min=1)


def fit(data: Data, end: int, cfg: Config = Config(), start: int = 0, seed0: int = 0) -> Ensemble:
    """Train from scratch on what was known before step `end`."""
    last = end - LATE - DAY        # later steps have no outcome yet
    if last - start < 5 * cfg.seq:
        raise ValueError(f"only {last - start} hours of history: too little to train on")
    sizes = [b - a for a, b in data.groups.values()]
    drift = drift_of(data, end - 1 - LATE)
    d, nets = tensors(data, drift), []
    for s in range(cfg.seeds):
        torch.manual_seed(1000 * seed0 + s)
        gen, rng = torch.Generator().manual_seed(77_000 + 1000 * seed0 + s), np.random.default_rng(1000 * seed0 + s)
        net = GoldNet(sizes, cfg).train()
        opt = torch.optim.AdamW(net.parameters(), lr=cfg.lr, weight_decay=cfg.decay)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, cfg.lr, total_steps=cfg.steps + 1, pct_start=0.2)
        avg = copy.deepcopy(net)
        for k in range(cfg.steps):
            _step(net, opt, loss_of(net, d, rng.integers(start, last - cfg.seq + 1, cfg.batch), end, cfg, gen))
            sched.step()
            with torch.no_grad():                          # the running average of the weights is the calmer network
                for a, b in zip(avg.parameters(), net.parameters()):
                    a.lerp_(b, 1 - min(0.98, k / (k + 10)))
        nets.append(avg.eval())
    return Ensemble(cfg, list(data.groups), sizes, nets, {"drift": drift, "trained_to": int(data.t[end - 1]), "hours": int(last - start)})


def _step(net: GoldNet, opt: torch.optim.Optimizer, loss: torch.Tensor) -> None:
    opt.zero_grad()
    if torch.isfinite(loss):
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 1.0)
        opt.step()


def learn(ens: Ensemble, home: Ensemble, data: Data, end: int, seed: int, d: dict | None = None,
          focus: tuple[int, int] | None = None, recent_days: int = 10, start: int = 0) -> Ensemble:
    """A few small steps on what became known before step `end`. home = the last fully trained weights. focus = the
    first and last step of a trade that just closed: its hours fill the recent part of every batch."""
    cfg, last = ens.cfg, end - LATE - DAY
    if last - start < 2 * cfg.seq:
        return ens
    d = d if d is not None else tensors(data, home.meta["drift"])
    lo, hi = (last - recent_days * DAY, last) if focus is None else (focus[0] + 1, focus[1] + 1)
    lo, hi = (int(np.clip(v, start + cfg.seq, last)) for v in (lo, hi))
    rng, out, new = np.random.default_rng(seed), ens.copy(), max(2, cfg.batch // 8)
    for net, h in zip(out.nets, home.nets):
        gen = torch.Generator().manual_seed(int(rng.integers(2 ** 31)))
        torch.manual_seed(int(rng.integers(2 ** 31)))
        opt = torch.optim.Adam(net.train().parameters(), lr=cfg.learn_lr)
        for _ in range(cfg.learn_steps):
            ends = np.r_[rng.integers(lo, hi + 1, new), rng.integers(start + cfg.seq, last + 1, 3 * new)]
            pull = sum(((a - b.detach()) ** 2).sum() for a, b in zip(net.parameters(), h.parameters()))
            _step(net, opt, loss_of(net, d, ends - cfg.seq, end, cfg, gen) + cfg.anchor * pull)
        if not all(torch.isfinite(q).all() for q in net.eval().parameters()):
            return ens   # never keep a broken network
    return out


# ------------------------------------------------------------------------------------------------ the answer
def _up(z: np.ndarray) -> np.ndarray:
    """P(outcome > 0) of a Student t with 4 degrees of freedom centred z widths above 0."""
    q = 1 + z * z / 4
    return 0.5 + 0.375 * z / np.sqrt(q) * (1 - z * z / (12 * q))


@torch.no_grad()
def predict(ens: Ensemble, data: Data, idx: np.ndarray, without: int | None = None) -> dict[str, np.ndarray]:
    """The answers at the given steps, each from its own last `seq` hours. book, net: the yearly Sharpe ratio of a long
    position now as the books see it, and what the network adds; doubt: how far its members disagree; up: the chance
    that gold is higher a day later. without = hide one input group from the network."""
    seq, idx = ens.cfg.seq, np.asarray(idx)
    if len(idx) and idx.min() < seq - 1:
        raise ValueError("not enough history before the first step")
    X, M = torch.as_tensor(data.X), torch.as_tensor(data.mask)
    if without is not None:
        M = M.clone()
        M[:, without] = 0
    mids, widths = [], []
    for a in range(0, len(idx), 1024):
        w = torch.as_tensor(idx[a:a + 1024])[:, None] + torch.arange(1 - seq, 1)[None]
        got = [n(X[w], M[w]) for n in ens.nets]
        mids.append(torch.stack([g[0][:, -1] for g in got]))
        widths.append(torch.stack([g[1][:, -1] for g in got]))
    if not mids:
        return {k: np.zeros(0) for k in ("book", "net", "doubt", "up")}
    mid, width = torch.cat(mids, 1).numpy().astype(float), torch.cat(widths, 1).numpy().astype(float)
    s, old = (mid * np.sqrt(PER_YEAR)).mean(-1), book(data)[idx]
    day = mid[..., 0] + old / np.sqrt(PER_YEAR[0]) + ens.meta["drift"] * np.sqrt(DAY)
    return {"book": old, "net": s.mean(0), "doubt": s.std(0), "up": _up(day / width[..., 0]).mean(0)}


def _evidence(parts: np.ndarray, week: np.ndarray, drift: np.ndarray | float) -> list[np.ndarray]:
    """What each forecast adds to the record once its week is over (0 before): the sums a regression needs. Hourly
    forecasts of a week overlap, so each counts for one hour of it."""
    h, per = HORIZONS[1], PER_YEAR[1]
    y = week - drift * np.sqrt(h)
    x = np.where(np.isfinite(y)[:, None], np.nan_to_num(parts) / np.sqrt(per), 0.0)
    y = np.nan_to_num(y)
    return [v / h for v in (x[:, 0] ** 2, x[:, 0] * x[:, 1], x[:, 1] ** 2, x[:, 0] * y, x[:, 1] * y)]


def _trust(a, b, c, u, v) -> np.ndarray:
    a, c, u, v = a + TRUST_WEIGHT, c + TRUST_WEIGHT, u + TRUST_WEIGHT * TRUST0[0], v + TRUST_WEIGHT * TRUST0[1]
    det = a * c - b * b
    return np.clip(np.stack([(c * u - b * v) / det, (a * v - b * u) / det], -1), 0, 1)


def trust_path(parts: np.ndarray, week: np.ndarray, drift: np.ndarray | float = 0.0) -> np.ndarray:
    """How far to believe each part of the forecast (steps x 2: books, network) at every step: the regression of what
    came on what was forecast, over the forecasts whose week was over by then, starting from TRUST0. In time order."""
    j = np.maximum(np.arange(len(week)) - LATE - HORIZONS[1] + 1, 0)
    return _trust(*(np.r_[0.0, np.cumsum(e)][j] for e in _evidence(parts, week, drift)))


def record_of(parts: np.ndarray, week: np.ndarray, drift: np.ndarray | float = 0.0, start: list[float] | None = None) -> list[float]:
    """The whole record as five sums (week: nan while it is not over), on top of an earlier one."""
    return [float(e.sum()) + s for e, s in zip(_evidence(parts, week, drift), start or [0.0] * 5)]


def trust_after(parts: np.ndarray, week: np.ndarray, drift: np.ndarray | float = 0.0, start: list[float] | None = None) -> np.ndarray:
    return _trust(*record_of(parts, week, drift, start))


def stance(parts: np.ndarray, trust: np.ndarray) -> np.ndarray:
    """The position it wants, -1 (short) to +1 (long)."""
    return np.clip((parts * trust).sum(-1), -1, 1)


def reasons(ens: Ensemble, data: Data, i: int) -> dict[str, float]:
    """What drives the network's part now: its forecast minus what it would be with one input group hidden."""
    at = np.array([i])
    full = predict(ens, data, at)["net"][0]
    return {g: round(float(full - predict(ens, data, at, without=k)["net"][0]), 3) for k, g in enumerate(ens.groups) if data.mask[i, k] > 0}
