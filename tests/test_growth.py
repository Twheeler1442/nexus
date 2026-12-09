"""The growing network: growth must not change what it already computes, and it must still learn."""
import numpy as np
import torch

from mnemo.growth import Expert, GrowingMoE, GrowthConfig, LearnerConfig, OnlineLearner, PageHinkley, Replay


def test_widen_preserves_function():
    torch.manual_seed(0)
    e = Expert(12, 8, 4)
    x = torch.randn(20, 12)
    before = e(x).detach()
    e.widen(20, noise=0.0)
    assert e.width == 20
    assert torch.allclose(before, e(x).detach(), atol=1e-5)


def test_spawn_preserves_function_at_birth():
    torch.manual_seed(0)
    net = GrowingMoE(10, 4, width=8)
    x = torch.randn(30, 10)
    before = net(x)[0].detach()
    i = net.spawn(torch.randn(10), noise=0.0)
    assert i == 1 and net.n_experts == 2
    assert torch.allclose(before, net(x)[0].detach(), atol=1e-5)


def test_novelty_is_higher_for_unfamiliar_inputs():
    torch.manual_seed(0)
    net = GrowingMoE(16, 4)
    home = torch.randn(1, 16)
    for _ in range(50):
        xi = home + 0.05 * torch.randn(1, 16)
        net.track(xi, torch.ones(1, 1))
    near = net.novelty(home + 0.05 * torch.randn(1, 16))
    far = net.novelty(-home)
    assert float(far) > float(near) + 0.5


def test_replay_relabel_and_drop():
    r = Replay(capacity=10)
    for i in range(5):
        r.add(np.zeros(3, np.float32), 1, key="sushi" if i < 3 else "jazz")
    assert r.relabel("sushi", 0) == 3
    assert all(it["y"] == 0 and it["w"] > 1 for it in r.items if it["key"] == "sushi")
    assert r.drop("jazz") == 2
    assert all(it["key"] != "jazz" for it in r.items)


def test_page_hinkley_flags_a_shift():
    ph = PageHinkley(delta=0.05, threshold=2.0, warmup=20)
    assert not any(ph.update(0.1) for _ in range(60))
    assert any(ph.update(1.5) for _ in range(20))


def _blobs(n, seed, flip=False):
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 2, n)
    X = rng.normal(0, 0.3, (n, 8)).astype(np.float32)
    X[:, 0] += np.where(y == 1, 1.0, -1.0)
    return X, (1 - y) if flip else y


def test_online_learner_learns_and_its_loss_falls():
    L = OnlineLearner("t", 8, 1, LearnerConfig(), width=8, seed=0)
    L.task = "binary"
    X, y = _blobs(200, 0)
    losses = [L.observe(x, int(t))["loss"] for x, t in zip(X, y)]
    assert np.mean(losses[-50:]) < 0.5 * np.mean(losses[:20])
    Xt, yt = _blobs(100, 1)
    acc = np.mean((L.predict(Xt).reshape(-1) > 0.5) == yt)
    assert acc > 0.9


def test_consolidate_anchors_weights_for_ewc():
    L = OnlineLearner("t", 8, 1, LearnerConfig(), width=8, seed=0)
    L.task = "binary"
    X, y = _blobs(80, 0)
    for x, t in zip(X, y):
        L.observe(x, int(t))
    L.consolidate()
    assert L.ewc_anchor and any(float(v[1].sum()) > 0 for v in L.ewc_anchor.values())


def test_growth_can_be_disabled():
    cfg = LearnerConfig(growth=GrowthConfig(enabled=False))
    L = OnlineLearner("t", 8, 1, cfg, width=8, seed=0)
    L.task = "binary"
    X, y = _blobs(150, 0)
    p0 = L.n_params()
    for x, t in zip(X, y):
        L.observe(x, int(t))
    assert L.n_params() == p0 and L.net.n_experts == 1


def test_state_round_trip_gives_identical_predictions():
    L = OnlineLearner("t", 8, 1, LearnerConfig(), width=8, seed=0)
    L.task = "binary"
    X, y = _blobs(120, 0)
    for x, t in zip(X, y):
        L.observe(x, int(t))
    L.net.widen(0)
    L._build_opt()
    M = OnlineLearner("t", 8, 1, LearnerConfig(), width=8, seed=1)
    M.task = "binary"
    M.load(L.state())
    assert np.allclose(L.predict(X[:10]), M.predict(X[:10]), atol=1e-6)
